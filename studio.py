#!/usr/bin/env python3
"""GPRO Avito AI 0.3 — offline-first desktop CRM, stdlib-only runtime.

Keeps the v0.2 database and secrets in %LOCALAPPDATA%\GPRO\AvitoAI.
All remote operations are read-only. Responses are drafts, never sent.
"""
import csv
import datetime as dt
import html
import io
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.parse
import urllib.error
import urllib.request
import zipfile
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import app

VERSION = "0.3.0"
BASE = app.BASE
DB = app.DB
BACKUPS = BASE / "backups"
BACKUPS.mkdir(parents=True, exist_ok=True)
CSRF = secrets.token_urlsafe(30)
LOCK = threading.RLock()
LAST = {"time": None, "items": 0, "chats": 0, "messages": 0, "warning": "", "account": ""}
STATUSES = ("Новый", "В работе", "Ожидает клиента", "Ожидает меня", "Сделка", "Закрыт", "Неактуально")
PRIORITIES = ("Обычный", "Высокий", "Срочный")
SAFE_CHARS = re.compile(r"^[A-Za-z0-9_\-]+$")


def cx():
    connection = app.conn()  # creates the v0.2 schema if it does not exist
    connection.execute("PRAGMA busy_timeout=10000")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("""CREATE TABLE IF NOT EXISTS crm (
        chat_id TEXT PRIMARY KEY, client_name TEXT DEFAULT '', phone TEXT DEFAULT '',
        priority TEXT DEFAULT 'Обычный', category TEXT DEFAULT '', tags TEXT DEFAULT '',
        followup TEXT DEFAULT '', amount REAL DEFAULT 0, updated REAL DEFAULT 0)""")
    connection.execute("""CREATE TABLE IF NOT EXISTS messages (
        id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, created INTEGER DEFAULT 0,
        direction TEXT DEFAULT '', kind TEXT DEFAULT '', text TEXT DEFAULT '',
        payload TEXT DEFAULT '', synced REAL DEFAULT 0)""")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_id, created)")
    connection.execute("""CREATE TABLE IF NOT EXISTS todos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT DEFAULT '', title TEXT NOT NULL,
        due TEXT DEFAULT '', done INTEGER DEFAULT 0, created REAL NOT NULL)""")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_todos_due ON todos(due,done)")
    connection.execute("""CREATE TABLE IF NOT EXISTS sync_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, kind TEXT, result TEXT)""")
    connection.commit()
    return connection


def val(s):
    return html.escape(str(s or ""), quote=True)


def log(kind, result):
    with cx() as c:
        c.execute("INSERT INTO sync_log(at, kind, result) VALUES(?,?,?)",
                  (time.time(), kind[:80], str(result)[:2000]))


def backup(force=False):
    """SQLite online backup; never copy API credentials into backup archives."""
    with LOCK:
        stamp = dt.datetime.now().strftime("%Y%m%d")
        path = BACKUPS / ("gpro_data_" + stamp + ".sqlite3")
        if force or not path.exists():
            temp = path.with_suffix(".tmp")
            with cx() as source:
                target = sqlite3.connect(temp)
                try:
                    source.backup(target)
                finally:
                    target.close()
            os.replace(temp, path)
        older = sorted(BACKUPS.glob("gpro_data_*.sqlite3"), reverse=True)
        for old in older[14:]:
            old.unlink(missing_ok=True)
        return path


def ready():
    with cx():
        pass
    backup()


def rows(query, args=()):
    with cx() as c:
        return [dict(r) for r in c.execute(query, args).fetchall()]


def item_count():
    return rows("SELECT count(*) n FROM items")[0]["n"]


def chat_count():
    return rows("SELECT count(*) n FROM chats")[0]["n"]


def visible_chats(search="", stage="", category="", priority="", unread=False, limit=500):
    sql = """SELECT c.*, COALESCE(n.stage,'Новый') AS stage,
        COALESCE(n.note,'') AS note, COALESCE(n.draft,'') AS draft,
        COALESCE(m.client_name,'') AS client_name, COALESCE(m.phone,'') AS phone,
        COALESCE(m.priority,'Обычный') AS priority,
        COALESCE(m.category,'') AS category, COALESCE(m.tags,'') AS tags,
        COALESCE(m.followup,'') AS followup, COALESCE(m.amount,0) AS amount,
        (SELECT count(*) FROM messages msg WHERE msg.chat_id=c.id) AS messages_count
        FROM chats c LEFT JOIN notes n ON c.id=n.chat_id
        LEFT JOIN crm m ON c.id=m.chat_id WHERE 1=1"""
    args = []
    if search:
        sql += " AND (c.title LIKE ? OR c.last_text LIKE ? OR c.id LIKE ? OR m.client_name LIKE ? OR m.tags LIKE ? OR n.note LIKE ?)"
        args += ["%" + search + "%"] * 6
    if stage:
        sql += " AND COALESCE(n.stage,'Новый')=?"
        args.append(stage)
    if category:
        sql += " AND COALESCE(m.category,'')=?"
        args.append(category)
    if priority:
        sql += " AND COALESCE(m.priority,'Обычный')=?"
        args.append(priority)
    if unread:
        sql += " AND c.unread > 0"
    sql += " ORDER BY CASE COALESCE(m.priority,'Обычный') WHEN 'Срочный' THEN 0 WHEN 'Высокий' THEN 1 ELSE 2 END, c.unread DESC, c.updated DESC LIMIT ?"
    args.append(min(2000, max(1, int(limit))))
    return rows(sql, args)


def chat_record(chat_id):
    x = rows("""SELECT c.*, COALESCE(n.stage,'Новый') AS stage,
        COALESCE(n.note,'') note, COALESCE(n.draft,'') draft,
        COALESCE(m.client_name,'') client_name, COALESCE(m.phone,'') phone,
        COALESCE(m.priority,'Обычный') priority, COALESCE(m.category,'') category,
        COALESCE(m.tags,'') tags, COALESCE(m.followup,'') followup,
        COALESCE(m.amount,0) amount
        FROM chats c LEFT JOIN notes n ON c.id=n.chat_id
        LEFT JOIN crm m ON c.id=m.chat_id WHERE c.id=?""", (chat_id,))
    return x[0] if x else None


def load_messages(chat_id, cap=150):
    return rows("""SELECT * FROM messages WHERE chat_id=? ORDER BY created DESC LIMIT ?""",
                (chat_id, min(cap, 500)))[::-1]


def remote_messages(chat_id):
    cr = app.credentials()
    if not cr:
        raise app.APIError(0, "Нужны ключи API в разделе «Подключение»")
    token = app.get_token(cr)
    profile = app.get_self(token)
    uid = profile.get("id") or profile.get("user_id") or (profile.get("user") or {}).get("id")
    if not uid:
        raise app.APIError(0, "Не удалось получить ID аккаунта")
    segment = urllib.parse.quote(str(chat_id), safe="")
    uid = urllib.parse.quote(str(uid), safe="")
    total = 0
    for page in range(5):  # up to 500 latest messages, avoid unbounded API calls
        data = app.http_json("GET", f"/messenger/v3/accounts/{uid}/chats/{segment}/messages/",
                             token, params={"limit": 100, "offset": page * 100})
        batch = data.get("messages") or data.get("resources") or data.get("items") or []
        if not isinstance(batch, list):
            break
        with cx() as c:
            for msg in batch:
                mid = str(msg.get("id") or "")
                if not mid:
                    continue
                content = msg.get("content") or {}
                txt = content.get("text") or content.get("value") or msg.get("text") or ""
                if isinstance(txt, (dict, list)):
                    txt = json.dumps(txt, ensure_ascii=False)
                direction = str(msg.get("direction") or msg.get("type") or "")
                created = int(msg.get("created") or msg.get("created_at") or 0)
                c.execute("""INSERT INTO messages(id,chat_id,created,direction,kind,text,payload,synced)
                    VALUES(?,?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET text=excluded.text, direction=excluded.direction,
                    kind=excluded.kind, payload=excluded.payload, synced=excluded.synced""",
                    (mid, str(chat_id), created, direction, str(msg.get("type") or ""),
                     str(txt)[:30000], json.dumps(msg, ensure_ascii=False)[:100000], time.time()))
                total += 1
        if len(batch) < 100:
            break
    log("messages", f"{chat_id}: {total}")
    return total


def sync_all():
    """Incremental upsert. Never deletes notes / messages / CRM data."""
    with LOCK:
        cr = app.credentials()
        if not cr:
            raise app.APIError(0, "Ключи API не настроены")
        token = app.get_token(cr)
        me = app.get_self(token)
        uid = me.get("id") or me.get("user_id") or (me.get("user") or {}).get("id")
        count_items = count_chats = 0
        warnings = []
        now = time.time()
        try:
            for page in range(1, 21):
                data = app.http_json("GET", "/core/v1/items", token,
                                     params={"per_page": 50, "page": page, "status": "active"})
                batch = data.get("resources") or data.get("items") or (data.get("result") or {}).get("items") or []
                if not isinstance(batch, list):
                    break
                with cx() as c:
                    for raw in batch:
                        x = app.norm_item(raw)
                        if not x["id"]:
                            continue
                        c.execute("""INSERT INTO items VALUES(?,?,?,?,?,?,?)
                            ON CONFLICT(id) DO UPDATE SET title=excluded.title,
                            price=excluded.price,status=excluded.status,url=excluded.url,
                            payload=excluded.payload,updated=excluded.updated""",
                            (x["id"], x["title"], x["price"], x["status"], x["url"],
                             json.dumps(raw, ensure_ascii=False), now))
                        count_items += 1
                if len(batch) < 50:
                    break
        except app.APIError as exc:
            warnings.append("Объявления: " + str(exc))
        if uid:
            try:
                for page in range(20):
                    data = app.http_json("GET",
                        f"/messenger/v2/accounts/{urllib.parse.quote(str(uid),safe='')}/chats",
                        token, params={"limit": 100, "offset": page * 100})
                    batch = data.get("chats") or data.get("resources") or []
                    if not isinstance(batch, list):
                        break
                    with cx() as c:
                        for raw in batch:
                            x = app.norm_chat(raw)
                            if not x["id"]:
                                continue
                            c.execute("""INSERT INTO chats VALUES(?,?,?,?,?,?,?)
                                ON CONFLICT(id) DO UPDATE SET item_id=excluded.item_id,
                                title=excluded.title,last_text=excluded.last_text,
                                unread=excluded.unread,payload=excluded.payload,updated=excluded.updated""",
                                (x["id"], x["item_id"], x["title"], x["last_text"],
                                 x["unread"], json.dumps(raw, ensure_ascii=False), now))
                            count_chats += 1
                    if len(batch) < 100:
                        break
            except app.APIError as exc:
                warnings.append("Переписки: " + str(exc))
        else:
            warnings.append("Авито не вернул ID аккаунта для Messenger API")
        LAST.update(time=now, items=count_items, chats=count_chats, warning="; ".join(warnings),
                    user_id=str(uid or ""),
                    account=str(me.get("name") or me.get("email") or uid or "Авито"))
        log("sync", json.dumps(LAST, ensure_ascii=False))
        backup(force=True)
        return LAST.copy()


def save_chat(d):
    cid = str(d.get("chat_id") or "")[:200]
    if not cid or not chat_record(cid):
        raise ValueError("Диалог не найден")
    stage = d.get("stage", "Новый") if d.get("stage") in STATUSES else "Новый"
    priority = d.get("priority", "Обычный") if d.get("priority") in PRIORITIES else "Обычный"
    try:
        amount = max(0, min(10**12, float(d.get("amount") or 0)))
    except ValueError:
        amount = 0
    with cx() as c:
        c.execute("""INSERT INTO notes(chat_id,stage,note,draft,updated) VALUES(?,?,?,?,?)
            ON CONFLICT(chat_id) DO UPDATE SET stage=excluded.stage,
            note=excluded.note,draft=excluded.draft,updated=excluded.updated""",
            (cid, stage, str(d.get("note") or "")[:20000], str(d.get("draft") or "")[:20000], time.time()))
        c.execute("""INSERT INTO crm(chat_id,client_name,phone,priority,category,tags,followup,amount,updated)
            VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(chat_id) DO UPDATE SET client_name=excluded.client_name,
            phone=excluded.phone,priority=excluded.priority,category=excluded.category,
            tags=excluded.tags,followup=excluded.followup,amount=excluded.amount,
            updated=excluded.updated""",
            (cid,str(d.get("client_name") or "")[:200],str(d.get("phone") or "")[:100],
             priority,str(d.get("category") or "")[:100],str(d.get("tags") or "")[:500],
             str(d.get("followup") or "")[:30],amount,time.time()))
    return cid


def safe_date(timestamp):
    try:
        return dt.datetime.fromtimestamp(float(timestamp)).strftime("%d.%m.%Y %H:%M")
    except (ValueError,TypeError,OSError,OverflowError):
        return "—"


def link_chat(chat):
    cid=chat["id"]
    raw = chat.get("payload") or "{}"
    try:
        data=json.loads(raw)
    except ValueError:
        data={}
    # Do not guess links; use a supplied link only from an Avito hostname.
    candidate=data.get("url") or ""
    if candidate.startswith("https://www.avito.ru/"):
        return candidate
    return ""


CSS = r"""
:root{color-scheme:dark;--bg:#08111f;--panel:#102238;--panel2:#142c46;--line:#284660;--txt:#eaf3ff;--muted:#91adc5;--cyan:#4bcaff;--green:#32dbb3;--orange:#ffc37e;--red:#ff8494}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--txt);font:14px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
a{color:#7edcff;text-decoration:none}a:hover{text-decoration:underline}
.shell{display:grid;grid-template-columns:230px minmax(0,1fr);min-height:100vh}
aside{background:#0d1d30;border-right:1px solid var(--line);padding:24px 14px;position:sticky;top:0;height:100vh}
.logo{font-size:22px;font-weight:850;margin:3px 12px 4px;letter-spacing:-.7px}.logo b{color:var(--cyan)}
.subtitle{color:var(--muted);font-size:11px;margin:0 12px 30px}
nav a{display:flex;align-items:center;padding:11px 13px;border-radius:12px;color:#cad9e8;margin:4px 0;font-weight:600}
nav a.active,nav a:hover{background:#1b3c58;color:#fff;text-decoration:none}
aside .footer{position:absolute;bottom:20px;padding:12px;font-size:12px;color:var(--muted)}
main{padding:27px clamp(16px,3vw,48px);min-width:0;max-width:1600px;width:100%;margin:auto}
.top{display:flex;align-items:center;justify-content:space-between;gap:15px;margin-bottom:26px;flex-wrap:wrap}
h1{font-size:25px;margin:0;line-height:1.2;letter-spacing:-.4px}h2{font-size:17px;margin:0 0 15px}h3{margin:0 0 8px;font-size:15px}
.muted{color:var(--muted)}small{font-size:12px;color:var(--muted)}
.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:15px;margin-bottom:20px}
.cols{display:grid;grid-template-columns:minmax(0,1.3fr) minmax(340px,1fr);gap:18px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:20px;margin-bottom:18px;min-width:0}
.kpi{font-size:31px;font-weight:800;letter-spacing:-1px;margin-top:8px;color:#69d2ff}
.accent{color:var(--cyan)}.ok{color:var(--green)}.warn{color:var(--orange)}
.btn{background:#22afe1;color:#041827;border:1px solid transparent;padding:10px 15px;border-radius:10px;font-weight:700;cursor:pointer;font:inherit;display:inline-block}
.btn:hover{filter:brightness(1.13);text-decoration:none}.btn.secondary{background:#23445e;color:#eff8ff;border-color:#37617c}
.btn.warn{background:#71502c;color:white}.btn.tiny{padding:5px 9px;font-size:12px}
.field{background:#0a1a2a;border:1px solid #335571;color:white;border-radius:9px;padding:10px 12px;font:inherit;width:100%;min-width:0}
.field:focus{outline:2px solid #3287b2}
textarea.field{min-height:108px;resize:vertical}
label{color:#bdd1e2;display:block;margin:10px 0 5px;font-size:12px;font-weight:650}
.toolbar{display:flex;gap:9px;align-items:center;flex-wrap:wrap;margin:15px 0}
.toolbar .field{width:auto;min-width:130px;flex:1}
.tablewrap{overflow-x:auto}.table{width:100%;border-collapse:collapse;text-align:left}
.table th{font-weight:550;color:#96b6cf;font-size:12px}.table th,.table td{padding:11px 9px;border-bottom:1px solid #27415b;vertical-align:middle}
.table tr:last-child td{border-bottom:0}
.pill{display:inline-block;background:#254b62;color:#c7e9fd;border-radius:99px;padding:3px 9px;font-size:11px;white-space:nowrap}
.pill.hot{background:#633e45;color:#ffd2d4}.pill.good{background:#1c594e;color:#bbffe7}
.flex{display:flex;gap:12px;align-items:center;flex-wrap:wrap}.grow{flex:1}
.bar{background:#193149;border-radius:10px;height:10px;overflow:hidden}.bar>span{display:block;background:linear-gradient(90deg,#2c8bad,#52d0f9);height:100%}
.notice{border-left:3px solid #ffbd73;padding:12px 15px;background:#302a23;border-radius:7px;margin:14px 0}
.success{border-left-color:#3bd7ad;background:#143d35}
details{border-bottom:1px solid var(--line);padding:12px 0}summary{cursor:pointer}
.message{background:#162e45;padding:11px 13px;margin:8px 0;border-radius:12px;max-width:85%;overflow-wrap:anywhere;white-space:pre-wrap}
.message.out{background:#214963;margin-left:auto}
.statrow{display:flex;justify-content:space-between;margin:9px 0;gap:8px}
.help{font-size:12px;color:var(--muted)}.chip{padding:4px 9px;border:1px solid #33526d;border-radius:50px;color:#b9daf1}
a.rowlink{display:block;padding:13px;border:1px solid #28465e;border-radius:12px;margin:8px 0;color:inherit}
a.rowlink:hover{background:#1a3b54;text-decoration:none}
@media(max-width:1050px){.grid{grid-template-columns:repeat(2,1fr)}.cols{grid-template-columns:1fr}}
@media(max-width:700px){.shell{grid-template-columns:1fr}aside{height:auto;position:static;padding:13px}nav{display:flex;overflow:auto}nav a{white-space:nowrap}.subtitle,aside .footer{display:none}main{padding:18px 12px}.grid{grid-template-columns:repeat(2,1fr)}.card{padding:14px}}
"""


def page(title, section, content, notice=""):
    menu = [("overview","Обзор","/"),("chats","Диалоги","/chats"),("items","Объявления","/items"),
            ("tasks","Задачи","/tasks"),("analytics","Аналитика","/analytics"),
            ("settings","Подключение","/settings"),("data","Данные и копии","/data")]
    nav = "".join(f'<a href="{url}" class="{"active" if section==key else ""}">{val(label)}</a>'
                  for key,label,url in menu)
    warn = f'<div class="notice">{val(notice)}</div>' if notice else ""
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>{val(title)} — GPRO Avito AI</title><style>{CSS}</style></head>
    <body><div class="shell"><aside><div class="logo">GPRO <b>Avito AI</b></div>
    <div class="subtitle">DESKTOP CRM · версия {VERSION}</div>
    <nav>{nav}</nav><div class="footer">Локальная база SQLite<br>Данные хранятся на этом ПК</div></aside>
    <main><div class="top"><div><h1>{val(title)}</h1><small>GPRO Avito AI · локальный режим</small></div>
    <div class="flex"><a href="/settings" class="btn secondary">Настройки</a>
    <form method="post" action="/sync" style="margin:0">{hidden()}<button class="btn">↻ Синхронизировать</button></form></div></div>
    {warn}{content}</main></div></body></html>"""


def hidden():
    return '<input type="hidden" name="csrf" value="' + val(CSRF) + '">'


def form(action, inner, button="Сохранить", button_class=""):
    return f'<form method="post" action="{val(action)}">{hidden()}{inner}<button class="btn {button_class}">{val(button)}</button></form>'


def overview():
    stats = rows("""SELECT
         (SELECT count(*) FROM items) items,
         (SELECT count(*) FROM chats) chats,
         (SELECT COALESCE(sum(unread),0) FROM chats) unread,
         (SELECT count(*) FROM todos WHERE done=0) tasks""")[0]
    stats_boxes = "".join(f'<div class="card"><small>{lab}</small><div class="kpi">{stats[key]}</div></div>'
                          for key,lab in [("items","Объявлений"),("chats","Диалогов"),
                                          ("unread","Непрочитанных"),("tasks","Открытых задач")])
    chats = visible_chats(limit=9)
    recent = "".join(f'<a class="rowlink" href="/chat?id={urllib.parse.quote(r["id"])}">'
                     f'<div class="flex"><strong class="grow">{val(r["client_name"] or r["title"])}</strong>'
                     f'<span class="pill">{val(r["stage"])}</span></div>'
                     f'<div class="muted">{val(r["last_text"][:110])}</div></a>' for r in chats)
    notes = rows("SELECT * FROM sync_log ORDER BY at DESC LIMIT 1")
    last = safe_date(notes[0]["at"]) if notes else "Нет синхронизации"
    tasks = rows("SELECT * FROM todos WHERE done=0 ORDER BY CASE WHEN due='' THEN 1 ELSE 0 END,due LIMIT 7")
    todo_html = "".join(f'<div class="statrow"><span>{val(r["title"])}</span><small>{val(r["due"] or "Без даты")}</small></div>' for r in tasks)
    warning = ""
    if not app.credentials():
        warning = "Подключение не настроено. Введите новые API-ключи Авито в разделе «Подключение»."
    return page("Обзор", "overview",
        f'<div class="grid">{stats_boxes}</div>'
        f'<div class="cols"><div class="card"><div class="flex"><h2 class="grow">Последние обращения</h2>'
        f'<a href="/chats">Все диалоги →</a></div>{recent or "<p class=muted>Пока пусто.</p>"}</div>'
        f'<div><div class="card"><h2>Синхронизация</h2><p>Последняя: <b>{last}</b></p>'
        f'<p class="help">Автоматического ответа клиентам нет. Синхронизация по кнопке. Данные не удаляются, если чат исчез из очередной выдачи.</p>'
        f'<a href="/data" class="btn secondary">Резервные копии</a></div>'
        f'<div class="card"><h2>Ближайшие задачи</h2>{todo_html or "<p class=muted>Задач пока нет.</p>"}'
        f'<a href="/tasks">Открыть задачи →</a></div></div></div>',
        warning)


def chats_page(params):
    q = (params.get("q", [""])[0] or "")[:120]
    st = params.get("stage", [""])[0]
    cat = params.get("category", [""])[0]
    pr = params.get("priority", [""])[0]
    unread = params.get("unread", [""])[0]=="1"
    allcats = [r["category"] for r in rows("SELECT DISTINCT category FROM crm WHERE category<>'' ORDER BY category")]
    sel = lambda name, options, value: (f'<select class="field" name="{name}">'
        + "".join(f'<option value="{val(opt)}" {"selected" if value==opt else ""}>{val(opt or "Все")}</option>' for opt in options)
        + "</select>")
    toolbar = (f'<form method="get" action="/chats" class="toolbar">'
               f'<input class="field" name="q" placeholder="Поиск по тексту, клиенту, заметкам..." value="{val(q)}">'
               + sel("stage",[""]+list(STATUSES),st)
               + sel("category",[""]+allcats,cat)
               + sel("priority",[""]+list(PRIORITIES),pr)
               + f'<label style="white-space:nowrap"><input type="checkbox" name="unread" value="1" {"checked" if unread else ""}> Только непрочитанные</label>'
               + '<button class="btn">Найти</button><a class="btn secondary" href="/chats">Сброс</a></form>')
    data=visible_chats(q,st,cat,pr,unread)
    table='<div class="tablewrap"><table class="table"><thead><tr><th>Клиент / объявление</th><th>Сообщение</th><th>Статус</th><th>Приоритет</th><th>Обновлено</th></tr></thead><tbody>'
    for x in data:
        table += (f'<tr><td><a href="/chat?id={urllib.parse.quote(x["id"])}"><strong>{val(x["client_name"] or x["title"])}</strong></a>'
                  f'<br><small>{val(x["category"] or x["title"])}</small></td>'
                  f'<td><span class="muted">{val(x["last_text"][:140])}</span> '
                  f'{"<span class=pill>● "+str(x["unread"])+"</span>" if x["unread"] else ""}</td>'
                  f'<td><span class="pill {"good" if x["stage"]=="Сделка" else ""}">{val(x["stage"])}</span></td>'
                  f'<td><span class="pill {"hot" if x["priority"]=="Срочный" else ""}">{val(x["priority"])}</span></td>'
                  f'<td><small>{safe_date(x["updated"])}</small></td></tr>')
    table += '</tbody></table></div>'
    return page("Диалоги", "chats", f'<div class="card"><p class="muted">Найдено: {len(data)}. Максимум 500 строк на странице.</p>{toolbar}{table}</div>')


def chat_page(params):
    cid=params.get("id",[""])[0]
    d=chat_record(cid)
    if not d:
        return page("Диалог не найден","chats",'<a href="/chats">Назад</a>')
    msg=load_messages(cid)
    msg_html=""
    for m in msg:
        direction = m.get("direction","")
        outgoing = direction in ("out", "outgoing", "sent", "sender")
        msg_html += (f'<div class="message {"out" if outgoing else ""}"><small>{safe_date(m["created"])}</small>'
                     f'<div>{val(m["text"] or "["+m["kind"]+"]")}</div></div>')
    if not msg:
        msg_html='<p class="muted">История сообщений пока не загружена. Последнее известное сообщение:</p><div class="message">'+val(d["last_text"])+'</div>'
    sel=lambda name,opts,value: f'<select class="field" name="{name}">' + "".join(
        f'<option {"selected" if op==value else ""}>{val(op)}</option>' for op in opts)+'</select>'
    sug=d["draft"] or app.draft_for(d["title"],d["last_text"])
    fields = f'<input type="hidden" name="chat_id" value="{val(cid)}">'
    fields += '<div class="cols"><div>'
    for key,label,placeholder in [("client_name","Имя клиента","Как обращаться"),("phone","Телефон","Если клиент предоставил"),
                                   ("category","Направление","Аренда / Ремонт / Игры"),("tags","Метки через запятую","VIP, повторный клиент")]:
        fields += f'<label>{label}</label><input class="field" name="{key}" value="{val(d[key])}" placeholder="{val(placeholder)}">'
    fields += '</div><div><label>Статус сделки</label>'+sel("stage",STATUSES,d["stage"])
    fields += '<label>Приоритет</label>'+sel("priority",PRIORITIES,d["priority"])
    fields += f'<label>Сумма сделки, ₽</label><input class="field" type="number" step="1" min="0" name="amount" value="{val(d["amount"])}">'
    fields += f'<label>Связаться повторно (ГГГГ-ММ-ДД)</label><input type="date" class="field" name="followup" value="{val(d["followup"])}"></div></div>'
    fields += f'<label>Заметки</label><textarea class="field" name="note">{val(d["note"])}</textarea>'
    fields += f'<label>Черновик ответа — НЕ отправляется клиенту</label><textarea class="field" name="draft">{val(sug)}</textarea>'
    task_form = (f'<input type="hidden" name="chat_id" value="{val(cid)}">'
                 '<label>Новая задача</label><input class="field" name="title" placeholder="Например: уточнить дату аренды" required>'
                 '<label>Срок</label><input class="field" type="date" name="due">')
    card=f'<div class="flex"><a href="/chats">← Все диалоги</a><span class="pill">{val(cid)}</span></div>'
    card+=f'<div class="cols" style="margin-top:16px"><div><div class="card"><h2>История сообщений</h2>'
    card+=form('/fetch-messages',f'<input type="hidden" name="chat_id" value="{val(cid)}">','Загрузить историю из Авито','secondary')
    card+= '<p class="help">История сохраняется локально. Авито может ограничивать доступ по тарифу.</p>'+msg_html+'</div></div>'
    card+='<div><div class="card"><h2>Карточка клиента</h2>'+form('/save-chat',fields)+'</div>'
    card+='<div class="card"><h2>Задачи по клиенту</h2>'
    related=rows("SELECT * FROM todos WHERE chat_id=? ORDER BY done,due",(cid,))
    card+=''.join(f'<div class="statrow">{val("✓ " if t["done"] else "○ ")} {val(t["title"])} <small>{val(t["due"])}</small></div>' for t in related)
    card+=form('/add-task',task_form,'Добавить задачу','secondary')+'</div></div></div>'
    return page(d["client_name"] or d["title"],"chats",card)


def items_page():
    data=rows("SELECT * FROM items ORDER BY updated DESC LIMIT 1000")
    content='<div class="card"><p class="help">Показываются сохранённые объявления. Изменения объявлений и их публикация пока недоступны.</p><div class="tablewrap"><table class="table"><tr><th>Название</th><th>ID</th><th>Цена</th><th>Статус</th><th>Обновлено</th></tr>'
    for r in data:
        title=val(r["title"])
        if r["url"].startswith("https://www.avito.ru/"):
            title=f'<a target="_blank" rel="noopener" href="{val(r["url"])}">{title}</a>'
        content+=f'<tr><td>{title}</td><td><small>{val(r["id"])}</small></td><td>{val(r["price"] or "—")}</td><td><span class="pill">{val(r["status"] or "—")}</span></td><td><small>{safe_date(r["updated"])}</small></td></tr>'
    return page("Объявления","items",content+"</table></div></div>")


def tasks_page():
    data=rows("SELECT * FROM todos ORDER BY done ASC,CASE WHEN due='' THEN 1 ELSE 0 END,due,created DESC LIMIT 500")
    content='<div class="card"><h2>Добавить задачу</h2>'+form('/add-task',
        '<input class="field" name="title" placeholder="Что нужно сделать?" required>'
        '<div class="flex"><input type="date" class="field" style="max-width:240px" name="due">'
        '<input class="field" style="max-width:240px" name="chat_id" placeholder="ID диалога (необязательно)"></div>',
        'Добавить')+'</div><div class="card"><h2>Мои задачи</h2>'
    for t in data:
        action="Вернуть" if t["done"] else "Выполнено"
        content+=f'<div class="statrow"><div><b style="{"text-decoration:line-through;opacity:.5" if t["done"] else ""}">{val(t["title"])}</b><br><small>Срок: {val(t["due"] or "не задан")}</small></div>'
        content+=form('/toggle-task',f'<input type="hidden" name="id" value="{t["id"]}">',action,'secondary')+'</div>'
    content+='</div>'
    return page("Задачи","tasks",content)


def analytics():
    stats=rows("""SELECT COALESCE(n.stage,'Новый') name,COUNT(*) n
        FROM chats c LEFT JOIN notes n ON c.id=n.chat_id
        GROUP BY COALESCE(n.stage,'Новый') ORDER BY n DESC""")
    categories=rows("""SELECT COALESCE(NULLIF(category,''),'Без категории') name,count(*) n
        FROM chats c LEFT JOIN crm m ON c.id=m.chat_id GROUP BY name ORDER BY n DESC""")
    deals=rows("""SELECT count(*) n,coalesce(sum(CASE WHEN n.stage='Сделка' THEN m.amount ELSE 0 END),0) revenue
        FROM crm m JOIN notes n ON n.chat_id=m.chat_id WHERE n.stage='Сделка'""")[0]
    total=chat_count()
    ratio=round((deals["n"] or 0)/total*100,1) if total else 0
    def bars(items):
        maxn=max([r["n"] for r in items] or [1])
        return "".join(f'<div class="statrow"><span>{val(r["name"])}</span><strong>{r["n"]}</strong></div>'
                       f'<div class="bar"><span style="width:{max(1,r["n"]*100/maxn):.1f}%"></span></div>' for r in items)
    return page("Аналитика","analytics",f'<div class="grid">'
        f'<div class="card"><small>Всего диалогов в базе</small><div class="kpi">{total}</div></div>'
        f'<div class="card"><small>Отмечено сделками</small><div class="kpi">{deals["n"]}</div></div>'
        f'<div class="card"><small>Доля отмеченных сделок</small><div class="kpi">{ratio}%</div></div>'
        f'<div class="card"><small>Сумма отмеченных сделок</small><div class="kpi">{deals["revenue"]:,.0f} ₽</div></div></div>'
        f'<div class="cols"><div class="card"><h2>Воронка: стадии</h2>{bars(stats)}</div>'
        f'<div class="card"><h2>Направления</h2>{bars(categories)}</div></div>'
        '<div class="card"><p class="help">Это аналитика локальной CRM, не официальная статистика просмотров и расходов Авито. '
        'Конверсия рассчитана как количество диалогов со статусом «Сделка» / число сохранённых диалогов. '
        'Выручка рассчитывается только по суммам, заполненным вручную.</p></div>')


def settings():
    cr=app.credentials()
    body='<div class="card"><h2>Авито API</h2>'
    body+=f'<div class="pill {"good" if cr else ""}">{"Ключи сохранены на этом ПК" if cr else "Не подключено"}</div>'
    body+='<div class="notice">Ключ, ранее показанный на скриншоте, следует отозвать и перевыпустить. Вводи новый секрет только локально. Не загружай его в GitHub и не публикуй в чатах.</div>'
    body+=form('/credentials','<label>Client ID</label><input class="field" name="client_id" required autocomplete="off">'
              '<label>Client Secret</label><input class="field" type="password" name="client_secret" required autocomplete="new-password">',
              'Сохранить ключи локально')
    body+='<p class="help">Пароль хранится в локальном файле профиля Windows в исходном формате. Для работы на общем компьютере рекомендуем отдельный защищённый профиль Windows.</p>'
    body+='<p class="help">Синхронизация по запросу; не отправляем ответы и не создаём объявления.</p></div>'
    return page("Подключение","settings",body)


def data_page():
    backups=sorted(BACKUPS.glob("gpro_data_*.sqlite3"), reverse=True)
    bhtml=''.join(f'<div class="statrow"><span>{val(f.name)}</span><small>{f.stat().st_size/1024:.0f} КБ</small></div>' for f in backups[:14])
    content='<div class="card"><h2>Где хранятся данные</h2><p class="muted">Основная база: <code>'+val(str(DB))+'</code></p>'
    content+='<p>После закрытия программы и перезапуска Windows данные остаются. Установщик не удаляет эту папку при обычном обновлении.</p>'
    content+='<div class="notice">Резервная копия содержит обращения и переписки — личные данные клиентов. Не отправляй её посторонним. API-ключи в копию не входят.</div>'
    content+=form('/backup','', 'Создать резервную копию сейчас')
    content+='<p><a class="btn secondary" href="/download-backup">Скачать последнюю резервную копию SQLite</a> <a class="btn secondary" href="/export-chats">Экспорт обращений CSV</a></p>'
    content+='<h3>Локальные резервные копии</h3>'+(bhtml or '<p class=muted>Пока нет.</p>')+'</div>'
    content+='<div class="card"><h2>Что сохранится при обновлении</h2><p>Объявления, чаты, история сообщений, статусы, заметки, черновики, задачи и сохранённые настройки API.</p>'
    content+='<p class="help">При удалении профиля пользователя Windows, переустановке Windows с очисткой диска или ручном удалении папки данные могут исчезнуть. Перед такими действиями сохрани копию на другой диск.</p></div>'
    return page("Данные и копии","data",content)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return
    def send(self,status,data,mime="text/html; charset=utf-8",filename=None):
        data=data.encode("utf-8") if isinstance(data,str) else data
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        if filename:
            self.send_header("Content-Disposition",f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)
    def redirect(self,path):
        self.send_response(303)
        self.send_header("Location",path)
        self.send_header("Content-Length","0")
        self.end_headers()
    def valid_host(self):
        host=self.headers.get("Host","").split(":")[0].lower()
        return host in ("127.0.0.1","localhost")
    def do_GET(self):
        if not self.valid_host():
            return self.send(403,"Неверный Host")
        parts=urllib.parse.urlsplit(self.path)
        path=parts.path
        params=urllib.parse.parse_qs(parts.query,keep_blank_values=True)
        try:
            if path=="/":
                return self.send(200,overview())
            if path=="/chats":
                return self.send(200,chats_page(params))
            if path=="/chat":
                return self.send(200,chat_page(params))
            if path=="/items":
                return self.send(200,items_page())
            if path=="/tasks":
                return self.send(200,tasks_page())
            if path=="/analytics":
                return self.send(200,analytics())
            if path=="/settings":
                return self.send(200,settings())
            if path=="/data":
                return self.send(200,data_page())
            if path=="/export-chats":
                report=rows("""SELECT c.id,c.title,c.last_text,c.unread,
                    COALESCE(n.stage,'Новый') stage,COALESCE(n.note,'') note,
                    COALESCE(n.draft,'') draft,COALESCE(m.client_name,'') client_name,
                    COALESCE(m.priority,'Обычный') priority,COALESCE(m.category,'') category,
                    COALESCE(m.tags,'') tags,COALESCE(m.amount,0) amount
                    FROM chats c LEFT JOIN notes n ON c.id=n.chat_id
                    LEFT JOIN crm m ON c.id=m.chat_id""")
                out=io.StringIO()
                wr=csv.writer(out,delimiter=";")
                columns=["id","title","last_text","unread","stage","note","draft",
                         "client_name","priority","category","tags","amount"]
                wr.writerow(columns)
                for r in report: wr.writerow([r[col] for col in columns])
                return self.send(200,("\ufeff"+out.getvalue()).encode("utf-8"),
                                 "text/csv; charset=utf-8","GPRO_chats.csv")
            if path=="/download-backup":
                back=backup(force=True)
                return self.send(200,back.read_bytes(),"application/octet-stream",back.name)
            return self.send(404,page("Страница не найдена","",'<a href="/">На главную</a>'))
        except Exception as exc:
            log("ui_error",repr(exc))
            return self.send(500,page("Ошибка","",'<p>Произошла ошибка. Проверь журнал или повтори действие.</p>'))
    def do_POST(self):
        if not self.valid_host():
            return self.send(403,"Неверный Host")
        if self.headers.get("Content-Type","").split(";")[0]!="application/x-www-form-urlencoded":
            return self.send(415,"Неверный Content-Type")
        try:
            n=int(self.headers.get("Content-Length","0"))
        except ValueError:
            return self.send(400,"Неверная длина запроса")
        if n<0 or n>100000:
            return self.send(413,"Слишком большой запрос")
        data=urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8","replace"),keep_blank_values=True)
        d={k:v[0] for k,v in data.items()}
        if not secrets.compare_digest(d.get("csrf",""),CSRF):
            return self.send(403,"CSRF token rejected")
        path=urllib.parse.urlsplit(self.path).path
        try:
            if path=="/sync":
                info=sync_all()
                msg=f'Объявлений в выдаче: {info["items"]}, чатов: {info["chats"]}. {info["warning"]}'
                return self.send(200,page("Результат синхронизации","overview",
                    '<div class="card"><h2>Синхронизация завершена</h2><p>'+val(msg)+'</p><a class="btn" href="/">Вернуться</a></div>'))
            if path=="/demo":
                app.demo()
                return self.redirect("/")
            if path=="/credentials":
                cid=d.get("client_id","").strip()
                secret=d.get("client_secret","").strip()
                if not cid or not secret:
                    raise ValueError("Заполни оба поля")
                file=app.CFG
                temp=file.with_suffix(".tmp")
                temp.write_text(json.dumps({"client_id":cid,"client_secret":secret}),encoding="utf-8")
                try: os.chmod(temp,0o600)
                except OSError: pass
                os.replace(temp,file)
                return self.redirect("/settings")
            if path=="/save-chat":
                cid=save_chat(d)
                return self.redirect("/chat?id="+urllib.parse.quote(cid))
            if path=="/fetch-messages":
                cid=d.get("chat_id","")
                if not chat_record(cid):
                    raise ValueError("Диалог не найден")
                count=remote_messages(cid)
                return self.send(200,page("История загружена","chats",
                    f'<div class="card">Получено сообщений: {count}. <a class="btn" href="/chat?id={urllib.parse.quote(cid)}">К диалогу</a></div>'))
            if path=="/add-task":
                title=d.get("title","").strip()[:500]
                due=d.get("due","")[:10]
                if not title:
                    raise ValueError("Введите задачу")
                if due and not re.fullmatch(r"\d{4}-\d{2}-\d{2}",due):
                    due=""
                cid=d.get("chat_id","")[:200]
                with cx() as c:
                    c.execute("INSERT INTO todos(chat_id,title,due,done,created) VALUES(?,?,?,0,?)",
                              (cid,title,due,time.time()))
                return self.redirect("/chat?id="+urllib.parse.quote(cid) if cid and chat_record(cid) else "/tasks")
            if path=="/toggle-task":
                try: tid=int(d.get("id","0"))
                except ValueError: tid=0
                with cx() as c:
                    c.execute("UPDATE todos SET done=CASE WHEN done=0 THEN 1 ELSE 0 END WHERE id=?",(tid,))
                return self.redirect("/tasks")
            if path=="/backup":
                backup(force=True)
                return self.redirect("/data")
            return self.send(404,"Unknown action")
        except (app.APIError,ValueError,urllib.error.URLError) as exc:
            log("request_error",str(exc))
            return self.send(200,page("Требуется внимание","",f'<div class="card"><div class="notice">{val(str(exc))}</div><a class="btn" href="/">На главную</a></div>'))
        except Exception as exc:
            log("request_error",repr(exc))
            return self.send(500,page("Ошибка","",'<div class="card">Не удалось выполнить действие. Данные сохранены. Попробуй ещё раз.</div>'))


def run():
    ready()
    server=ThreadingHTTPServer(("127.0.0.1",8765),Handler)
    print("GPRO Avito AI 0.3: http://127.0.0.1:8765")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__=="__main__":
    run()
