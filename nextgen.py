#!/usr/bin/env python3
"""GPRO Avito AI 0.5 — customer-first local desktop CRM.

Built as an additive compatibility layer over the working 0.4 core:
* No paid AI, no message sending, no listing mutation.
* Existing SQLite notes, credentials, CRM fields and messages remain untouched.
* Avito real timestamps are separate from "last synced"; unknown stays unknown.
* API raw payloads are interpreted defensively, never fabricated.
"""
import datetime as dt
import json
import re
import secrets
import time
import urllib.parse
from collections import Counter

import pro
import studio
import app

VERSION = "0.5.0"
E = studio.val
Q = lambda s: urllib.parse.quote(str(s), safe="")
ACTIVE_STAGES = {"Новый", "В работе", "Ожидает клиента", "Ожидает меня"}
ENDED_STAGES = {"Сделка", "Закрыт", "Неактуально"}
CATEGORIES = ("Аренда", "Ремонт и техника", "Игры и мероприятия", "Бизнес-услуги", "Здоровье и массаж", "Продажа товаров", "Другое")

CSS = r"""
/* GPRO Avito AI 0.5 — unified desktop experience */
:root{--accent:#44c7ed;--danger:#ffad98}
main{align-self:start;padding-top:26px;min-height:100vh}
.top{margin-bottom:20px}
.top h1{letter-spacing:-.7px;font-size:26px}
.card{border-radius:16px}
.workspace-hero{padding:21px 24px;border-radius:17px;border:1px solid #335c75;
 background:linear-gradient(110deg,#133a50,#102339 66%);margin-bottom:18px}
.workspace-hero h2{font-size:21px;margin:0 0 5px}
.workspace-hero p{margin:0;color:#a6c4d5}
.k-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:13px;margin:15px 0}
.k-box{background:#12283e;border:1px solid #2c4b65;border-radius:15px;padding:17px}
.k-box strong{font-size:27px;color:#65d4fa;display:block;margin:4px 0}
.two-cols{display:grid;grid-template-columns:1.55fr 1fr;gap:15px}
.inbox{display:grid;grid-template-columns:minmax(295px,39%) 1fr;gap:0;min-height:570px;
 background:#102238;border:1px solid #2b5069;border-radius:16px;overflow:hidden}
.inbox-list{border-right:1px solid #2b5069;max-height:calc(100vh - 265px);overflow:auto}
.inbox-entity{display:block;color:#dfeefa;padding:15px 17px;border-bottom:1px solid #29445b}
.inbox-entity:hover,.inbox-entity.selected{background:#1b3c56;color:#fff;text-decoration:none}
.inbox-entity strong{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.inbox-entity .preview{color:#9db7cb;font-size:12px;line-height:1.45;margin:5px 0;
 display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}
.inbox-main{padding:22px;min-width:0}
.inbox-head{display:flex;justify-content:space-between;align-items:flex-start;gap:15px;margin-bottom:17px}
.row-gap{display:flex;flex-wrap:wrap;gap:7px;align-items:center}
.t-pill{display:inline-flex;font-size:11px;padding:3px 8px;border-radius:20px;background:#22445d;color:#cee5f6}
.t-pill.fresh{background:#1b544a;color:#a8ffdf}.t-pill.old{background:#394653;color:#c0ccd5}
.msgbox{background:#192f45;border:1px solid #2d4d67;border-radius:14px;padding:13px 15px;margin:9px 0;white-space:pre-wrap;overflow-wrap:anywhere}
.msgbox.out{background:#1b445c;margin-left:12%}
.msglog{max-height:410px;overflow:auto;padding-right:8px}
.wraptext{overflow-wrap:anywhere}
.mini-action{display:inline-block;border:1px solid #3b627b;border-radius:9px;color:#d8f1ff;padding:7px 10px;background:#183650;font-size:12px;cursor:pointer}
.mini-action:hover{background:#24516d;text-decoration:none}
.filterbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:12px}
.filterbar .field{flex:1;min-width:120px}
.taglist{display:flex;flex-wrap:wrap;gap:5px;margin:9px 0}
.timeline{max-height:460px;overflow:auto}
.timeline-item{padding:14px;border:1px solid #2d4d64;border-radius:12px;margin:9px 0;background:#162d43}
.timeline-item:hover{background:#1e3c55}
.muted-sm{font-size:11px;color:#91adc5}
.mini-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.empty{padding:45px 18px;text-align:center;color:#9eb8c9}
.banner-note{background:#172d40;border:1px solid #365770;border-radius:12px;padding:13px 16px}
.stagebar{display:flex;flex-wrap:wrap;gap:8px}
.stagebar form{margin:0}
@media(max-width:1150px){.k-grid{grid-template-columns:repeat(2,1fr)}.two-cols{grid-template-columns:1fr}}
@media(max-width:800px){.inbox{grid-template-columns:1fr}.inbox-list{max-height:300px;border-bottom:1px solid #2b5069}
.inbox-main{padding:14px}.mini-grid{grid-template-columns:1fr}}
"""


def ensure():
    pro.ready()
    with studio.cx() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS chat_meta(
            chat_id TEXT PRIMARY KEY, buyer_name TEXT DEFAULT '',
            listing_title TEXT DEFAULT '', listing_id TEXT DEFAULT '',
            event_time INTEGER DEFAULT 0, event_kind TEXT DEFAULT '',
            inferred_category TEXT DEFAULT '', source TEXT DEFAULT '',
            enriched_at REAL DEFAULT 0)""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_chat_meta_event ON chat_meta(event_time)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_chat_meta_listing ON chat_meta(listing_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_chat_meta_category ON chat_meta(inferred_category)")


def as_epoch(value):
    """Valid unix seconds/milliseconds or ISO dates. Zero means unknown."""
    if value is None or value == "":
        return 0
    try:
        if isinstance(value,(int,float)) or str(value).strip().replace(".","",1).isdigit():
            number=float(value)
            if number>10**12:
                number/=1000
            return int(number) if 946684800<=number<=4102444800 else 0
        if isinstance(value,str):
            s=value.strip().replace("Z","+00:00")
            return int(dt.datetime.fromisoformat(s).timestamp())
    except (ValueError,TypeError,OverflowError,OSError):
        pass
    return 0


def category_for(title):
    t=(title or "").lower()
    for words,cat in [
        (("аренд","прокат","partybox","палатк","сапборд","сап-доск"),"Аренда"),
        (("массаж","оздоров","биокера","maxfit"),"Здоровье и массаж"),
        (("мафия","бункер","тимбилдинг","cashflow","денежный поток","ведущ"),"Игры и мероприятия"),
        (("соцконтракт","бизнес-план","субсид","господдерж","консультац"),"Бизнес-услуги"),
        (("ремонт","ноутбук","компьютер","настройка windows"),"Ремонт и техника"),
        (("продажа","продам","самокат","игровой компьютер","монитор"),"Продажа товаров"),
    ]:
        if any(word in t for word in words):
            return cat
    return ""


def get_buyer(raw, account_id=""):
    """Avito users list may include seller; never assume users[0] is buyer."""
    users=raw.get("users") or []
    if not isinstance(users,list):
        users=[]
    me=str(account_id or "")
    if not me and len(users)>1:
        return ""  # Ambiguous participants: do not label seller as buyer.
    for user in users:
        if not isinstance(user,dict):
            continue
        uid=str(user.get("id") or user.get("user_id") or "")
        if me and uid==me:
            continue
        name=user.get("name") or user.get("display_name") or ""
        if name:
            return str(name)[:160]
    one=raw.get("user") or {}
    if isinstance(one,dict) and (not me or str(one.get("id") or "")!=me):
        return str(one.get("name") or "")[:160]
    return ""


def extract(raw, account_id="", known_item_title=""):
    context=raw.get("context") or {}
    val=context.get("value") or {} if isinstance(context,dict) else {}
    item=raw.get("item") or val
    if not isinstance(item,dict):
        item={}
    last=raw.get("last_message") or {}
    if not isinstance(last,dict):
        last={}
    listing=str(item.get("title") or known_item_title or "")
    listing_id=str(item.get("id") or raw.get("item_id") or "")
    when=as_epoch(last.get("created") or last.get("created_at") or last.get("timestamp") or
                  raw.get("updated") or raw.get("updated_at"))
    return {"buyer_name":get_buyer(raw,account_id),
            "listing_title":listing[:500],
            "listing_id":listing_id[:100],
            "event_time":when,
            "event_kind":str(last.get("type") or "")[:40],
            "inferred_category":category_for(listing),
            "source":"avito_raw"}


def enrich_all(account_id=""):
    """Run after sync. Does not overwrite manually edited CRM fields or statuses."""
    items=studio.rows("SELECT id,title FROM items")
    byid={str(i["id"]):i["title"] for i in items}
    chats=studio.rows("SELECT id,item_id,title,payload FROM chats")
    n=0
    with studio.cx() as c:
        for ch in chats:
            try: raw=json.loads(ch["payload"] or "{}")
            except (TypeError,ValueError): continue
            if not isinstance(raw,dict) or raw.get("demo"):
                continue
            m=extract(raw,account_id,byid.get(str(ch["item_id"]),ch["title"] if ch["title"]!="Диалог" else ""))
            old=c.execute("SELECT buyer_name,listing_title,listing_id,event_time,inferred_category FROM chat_meta WHERE chat_id=?",
                          (ch["id"],)).fetchone()
            if old:
                for key in ("buyer_name","listing_title","listing_id","event_time","inferred_category"):
                    if not m.get(key):
                        m[key]=old[key]
            c.execute("""INSERT INTO chat_meta(chat_id,buyer_name,listing_title,listing_id,event_time,event_kind,inferred_category,source,enriched_at)
                VALUES(?,?,?,?,?,?,?,?,?)
                ON CONFLICT(chat_id) DO UPDATE SET buyer_name=excluded.buyer_name,
                listing_title=excluded.listing_title,listing_id=excluded.listing_id,
                event_time=excluded.event_time,event_kind=excluded.event_kind,
                inferred_category=excluded.inferred_category,source=excluded.source,
                enriched_at=excluded.enriched_at""",
                (ch["id"],m["buyer_name"],m["listing_title"],m["listing_id"],m["event_time"],
                 m["event_kind"],m["inferred_category"],m["source"],time.time()))
            n+=1
    return n


def data_set(query="",scope="recent",category="",stage="",limit=700):
    sql="""SELECT c.id,c.title,c.item_id,c.last_text,c.unread,c.updated,c.payload,
      COALESCE(n.stage,'Новый') AS stage,COALESCE(n.note,'') AS note,
      COALESCE(n.draft,'') AS draft, COALESCE(m.client_name,'') AS client_name,
      COALESCE(m.priority,'Обычный') AS priority,
      COALESCE(m.category,'') AS category,COALESCE(m.tags,'') AS tags,
      COALESCE(m.phone,'') AS phone, COALESCE(m.amount,0) AS amount,
      COALESCE(t.buyer_name,'') AS buyer_name,
      COALESCE(t.listing_title,'') AS listing_title,
      COALESCE(t.listing_id,'') AS listing_id,
      COALESCE(t.event_time,0) AS event_time,
      COALESCE(t.inferred_category,'') AS inferred_category,
      (SELECT count(*) FROM messages msg WHERE msg.chat_id=c.id) AS message_count
      FROM chats c LEFT JOIN notes n ON n.chat_id=c.id
      LEFT JOIN crm m ON m.chat_id=c.id
      LEFT JOIN chat_meta t ON t.chat_id=c.id
      WHERE 1=1"""
    args=[]
    if query:
        sql+=" AND (c.last_text LIKE ? OR c.title LIKE ? OR m.client_name LIKE ? OR t.buyer_name LIKE ? OR t.listing_title LIKE ? OR c.id LIKE ?)"
        args.extend(["%"+query+"%"]*6)
    if stage:
        sql+=" AND COALESCE(n.stage,'Новый')=?"
        args.append(stage)
    if category:
        sql+=" AND COALESCE(NULLIF(m.category,''),t.inferred_category,'')=?"
        args.append(category)
    if scope=="recent":
        sql+=" AND t.event_time >= ?"
        args.append(int(time.time())-30*86400)
    elif scope=="week":
        sql+=" AND t.event_time >= ?"
        args.append(int(time.time())-7*86400)
    elif scope=="unknown":
        sql+=" AND COALESCE(t.event_time,0)=0"
    elif scope=="unread":
        sql+=" AND c.unread>0"
    elif scope=="archive":
        sql+=" AND (COALESCE(t.event_time,0)<? OR COALESCE(t.event_time,0)=0)"
        args.append(int(time.time())-30*86400)
    sql+=" ORDER BY CASE WHEN c.unread>0 THEN 0 ELSE 1 END, t.event_time DESC, c.id LIMIT ?"
    args.append(min(2000,max(1,int(limit))))
    return studio.rows(sql,args)


def display_name(r):
    for value in (r.get("client_name"), r.get("buyer_name"), r.get("listing_title")):
        if value:
            return value
    if r.get("title") and r.get("title")!="Диалог":
        return r["title"]
    return "Клиент Авито"


def listing_name(r):
    return r.get("listing_title") or (r.get("title") if r.get("title")!="Диалог" else "") or "Объявление не определено"


def freshness(r):
    when=int(r.get("event_time") or 0)
    if not when:
        return ("Дата неизвестна","old")
    days=max(0,(int(time.time())-when)//86400)
    if days<=1:
        return ("Сегодня" if days==0 else "Вчера","fresh")
    if days<=30:
        return (f"{days} дн. назад","")
    return (f"{days} дн. назад","old")


def page(title,section,content):
    text=pro.page(title,section,content)
    text=text.replace('DESKTOP CRM · версия 0.4.0','DESKTOP CRM · версия 0.5.0')
    text=text.replace('<a href="/chats"', '<a href="/workspace" class="'+('active' if section=="workspace" else "")+'">Рабочий стол</a><a href="/chats"',1)
    text=text.replace("</style></head>",CSS+"</style></head>",1)
    return text


def mini_label(r):
    label,kind=freshness(r)
    return f'<span class="t-pill {kind}">{E(label)}</span>'


def stats():
    total=studio.chat_count()
    known=studio.rows("SELECT count(*) n FROM chat_meta WHERE event_time>0")[0]["n"]
    recent=studio.rows("SELECT count(*) n FROM chat_meta WHERE event_time>=?",(int(time.time())-30*86400,))[0]["n"]
    unread=studio.rows("SELECT COALESCE(sum(unread),0) n FROM chats")[0]["n"]
    grouped=studio.rows("""SELECT count(*) n,COALESCE(NULLIF(m.category,''),t.inferred_category,'') cat
       FROM chats c LEFT JOIN crm m ON m.chat_id=c.id LEFT JOIN chat_meta t ON t.chat_id=c.id
       GROUP BY cat ORDER BY n DESC""")
    return total,known,recent,unread,grouped


def workspace():
    total,known,recent,unread,grouped=stats()
    cards=[("Всего диалогов",total),("С известной датой",known),
           ("За последние 30 дней",recent),("Непрочитанных",unread)]
    content='<div class="workspace-hero"><h2>Клиенты, объявления и продажи в одном окне</h2>'
    content+='<p>Важные обращения отделены от старого архива. Ручные заметки и статусы сохраняются.</p></div>'
    content+='<div class="k-grid">'+''.join(f'<div class="k-box"><small>{E(n)}</small><strong>{v}</strong></div>' for n,v in cards)+'</div>'
    content+='<div class="two-cols"><div class="card"><div class="captionrow"><h2>Актуальные обращения</h2><a href="/inbox?scope=recent">Открыть все →</a></div>'
    recent_chats=data_set(scope="recent",limit=12)
    if not recent_chats:
        content+='<div class="empty">Нет обращений с подтверждённой датой за последний месяц.<p>Открой архив или обнови данные Авито.</p></div>'
    for ch in recent_chats:
        content+=f'<a class="inbox-entity" href="/inbox?id={Q(ch["id"])}&scope=recent"><div class="captionrow"><strong>{E(display_name(ch))}</strong>{mini_label(ch)}</div>'
        content+=f'<div class="preview">{E(ch["last_text"][:170])}</div><small>{E(listing_name(ch))}</small></a>'
    content+='</div><div><div class="card"><h2>Направления</h2>'
    for g in grouped[:10]:
        content+=f'<div class="statrow"><span>{E(g["cat"] or "Не определено")}</span><b>{g["n"]}</b></div>'
    content+='</div><div class="card"><h2>Не теряем историю</h2><p class="muted">Старые диалоги доступны в архиве. Новые записи не удаляют ваши заметки.</p>'
    content+=f'<a class="btn secondary" href="/inbox?scope=archive">Открыть архив</a> <a class="btn secondary" href="/health">Проверить базу</a></div></div></div>'
    return page("Рабочий стол","workspace",content)


def filters(params,endpoint="/inbox"):
    q=(params.get("q",[""])[0] or "")[:100]
    scope=(params.get("scope",["recent"])[0] or "recent")
    if scope not in ("recent","week","all","archive","unread","unknown"):
        scope="recent"
    category=params.get("category",[""])[0]
    stage=params.get("stage",[""])[0]
    scopes=[("recent","30 дней"),("week","7 дней"),("all","Все"),("archive","Архив"),("unread","Непрочитанные"),("unknown","Без даты")]
    def dropdown(name,opts,current):
        return '<select class="field" name="'+name+'">'+''.join(
            f'<option value="{E(v)}" {"selected" if v==current else ""}>{E(label)}</option>'
            for v,label in opts)+'</select>'
    form=(f'<form method="get" action="{endpoint}" class="filterbar">'
          f'<input class="field" name="q" value="{E(q)}" placeholder="Поиск по клиентам и сообщениям">'
          +dropdown("scope",scopes,scope)+dropdown("category",[("","Все направления")]+[(x,x) for x in CATEGORIES],category)
          +dropdown("stage",[("","Все этапы")]+[(s,s) for s in studio.STATUSES],stage)
          +'<button class="btn">Применить</button></form>')
    return form,dict(q=q,scope=scope,category=category,stage=stage)


def conversation_content(ch):
    cid=ch["id"]
    messages=studio.load_messages(cid,cap=300)
    content=f'<div class="inbox-head"><div><h2>{E(display_name(ch))}</h2><div class="muted-sm">{E(listing_name(ch))}</div></div>{mini_label(ch)}</div>'
    content+=f'<div class="taglist"><span class="t-pill">{E(ch["category"] or ch["inferred_category"] or "Направление не задано")}</span>'
    content+=f'<span class="t-pill">{E(ch["stage"])}</span><span class="t-pill">{len(messages)} сообщений сохранено</span></div>'
    if messages:
        content+='<div class="msglog">'
        for m in messages:
            outbound=m.get("direction","") in ("out","outgoing","sent","sender")
            timestamp=studio.safe_date(m.get("created"))
            txt=m.get("text") or "["+str(m.get("kind") or "вложение")+"]"
            content+=f'<div class="msgbox {"out" if outbound else ""}"><small>{E(timestamp)}</small><div class="wraptext">{E(txt)}</div></div>'
        content+='</div>'
    else:
        content+='<div class="msgbox"><small>Последнее сообщение из списка Авито</small><p class="wraptext">'+E(ch["last_text"])+'</p></div>'
        content+='<div class="banner-note"><small>Полная история этого диалога ещё не загружена. Она запрашивается отдельно через Messenger API.</small></div>'
    content+='<div class="row-gap" style="margin-top:15px">'
    content+=studio.form("/fetch-messages",f'<input type="hidden" name="chat_id" value="{E(cid)}">','Загрузить историю','secondary')
    content+=f'<a class="btn secondary" href="/chat?id={Q(cid)}">Карточка клиента</a></div>'
    next_options=["В работе","Ожидает клиента","Ожидает меня","Сделка","Закрыт","Неактуально"]
    content+='<h3 style="margin-top:22px">Этап обращения</h3><div class="stagebar">'
    for st in next_options:
        if st==ch["stage"]:
            continue
        content+=studio.form("/quick-stage",f'<input type="hidden" name="chat_id" value="{E(cid)}"><input type="hidden" name="stage" value="{E(st)}">',
                             st,"secondary")
    content+='</div><p class="muted-sm">Изменение этапа не отправляет сообщение на Авито.</p>'
    return content


def inbox(params):
    toolbar,flt=filters(params)
    selection=params.get("id",[""])[0]
    data=data_set(query=flt["q"],scope=flt["scope"],category=flt["category"],stage=flt["stage"],limit=700)
    selected=next((x for x in data if x["id"]==selection),None)
    if not selected and data:
        selected=data[0]
    content='<div class="workspace-hero"><h2>Входящие и архив</h2><p>Чаты сортируются по времени реального сообщения, а не времени синхронизации.</p></div>'
    content+=toolbar+f'<p class="muted-sm">Найдено: {len(data)}. Показаны первые 700 записей. Неизвестные даты не считаются новыми.</p>'
    content+='<div class="inbox"><div class="inbox-list">'
    for ch in data:
        active="selected" if selected and selected["id"]==ch["id"] else ""
        query=dict(params)
        query["id"]=[ch["id"]]
        href="/inbox?"+urllib.parse.urlencode({k:v[0] for k,v in query.items()})
        content+=f'<a class="inbox-entity {active}" href="{E(href)}"><div class="captionrow"><strong>{E(display_name(ch))}</strong>'
        content+=f'<span class="t-pill">{"● "+str(ch["unread"]) if ch["unread"] else E(ch["stage"])}</span></div>'
        content+=f'<div class="preview">{E(ch["last_text"][:240])}</div><div class="captionrow"><small>{E(listing_name(ch))}</small>{mini_label(ch)}</div></a>'
    if not data:
        content+='<div class="empty">Нет диалогов по выбранным фильтрам.</div>'
    content+='</div><div class="inbox-main">'
    content+=conversation_content(selected) if selected else '<div class="empty">Выбери чат слева.</div>'
    content+='</div></div>'
    return page("Диалоги","chats",content)


def pipeline(params):
    stage=params.get("stage",[""])[0]
    scope=params.get("scope",["recent"])[0]
    if scope not in ("recent","week","all"):
        scope="recent"
    data=data_set(scope=scope,limit=1500)
    lanes=[("Новый","Неразобранные"),("В работе","В работе"),
           ("Ожидает клиента","Ждём клиента"),("Ожидает меня","Мой шаг"),
           ("Сделка","Сделки"),("Закрыт","Закрыто"),("Неактуально","Неактуально")]
    selected=[(a,b) for a,b in lanes if not stage or stage==a]
    content='<div class="workspace-hero"><h2>Воронка без перегрузки старыми чатами</h2>'
    content+='<p>По умолчанию показываем только обращения за 30 дней. Старые чаты доступны в режиме «Все».</p></div>'
    content+='<form method="get" action="/pipeline" class="filterbar"><select class="field" name="scope">'
    for key,label in (("recent","Последние 30 дней"),("week","Последние 7 дней"),("all","Вся история")):
        content+=f'<option value="{key}" {"selected" if key==scope else ""}>{label}</option>'
    content+='</select><button class="btn">Показать</button></form><div class="kanban">'
    for key,label in selected:
        group=[x for x in data if x["stage"]==key]
        content+=f'<section class="lane"><div class="lanehead"><strong>{E(label)}</strong><span class="t-pill">{len(group)}</span></div>'
        for ch in group[:30]:
            content+=f'<a class="lanecard" href="/inbox?id={Q(ch["id"])}&scope=all"><b>{E(display_name(ch))}</b>'
            content+=f'<div class="preview">{E(ch["last_text"][:110])}</div><small>{E(listing_name(ch))}</small>{mini_label(ch)}</a>'
        if len(group)>30:
            content+='<p class="muted-sm">Показаны 30 из '+str(len(group))+' — полный список доступен в диалогах.</p>'
        if not group:
            content+='<p class="muted-sm">Пока пусто.</p>'
        content+='</section>'
    content+='</div>'
    return page("Доска сделок","pipeline",content)


def analytics():
    total,known,recent,unread,grouped=stats()
    coverage=round(known/max(total,1)*100,1)
    content='<div class="workspace-hero"><h2>Аналитика без ложной срочности</h2>'
    content+='<p>Разделяем подтверждённую активность клиентов и неизвестные даты; статистика не заменяет кабинет Авито.</p></div>'
    rows=[("Всего чатов",total),("Реальная дата известна",known),
          ("Активность за 30 дней",recent),("Непрочитанных",unread)]
    content+='<div class="k-grid">'+''.join(f'<div class="k-box"><small>{E(t)}</small><strong>{num}</strong></div>' for t,num in rows)+'</div>'
    content+='<div class="two-cols"><div class="card"><h2>Распределение по направлениям</h2>'
    denom=max([r["n"] for r in grouped] or [1])
    for g in grouped[:12]:
        content+=f'<div class="statrow"><span>{E(g["cat"] or "Не определено")}</span><b>{g["n"]}</b></div>'
        content+=f'<div class="progressline"><i style="width:{g["n"]/denom*100:.1f}%"></i></div>'
    content+='</div><div><div class="card"><h2>Качество данных</h2>'
    content+=f'<div class="statrow"><span>Есть реальная дата</span><b>{coverage}%</b></div>'
    content+=f'<div class="statrow"><span>Без известной даты</span><b>{max(0,total-known)}</b></div>'
    content+='<p class="muted-sm">Пока Авито не предоставляет дату в выгрузке, такой чат не считается свежим. Дату синхронизации используем только как технический показатель.</p></div>'
    stage_data=studio.rows("SELECT COALESCE(stage,'Новый') stage, count(*) n FROM notes GROUP BY stage")
    content+='<div class="card"><h2>Проставленные этапы</h2>'
    for s in stage_data:
        content+=f'<div class="statrow"><span>{E(s["stage"])}</span><b>{s["n"]}</b></div>'
    content+='<p class="muted-sm">Это вручную отмеченные этапы CRM, а не автоматически подтверждённые продажи.</p></div></div></div>'
    return page("Аналитика","analytics",content)


old_handler=pro.Handler

class Handler(old_handler):
    def do_GET(self):
        if not self.valid_host():
            return self.send(403,"Неверный Host")
        parts=urllib.parse.urlsplit(self.path)
        p=urllib.parse.parse_qs(parts.query,keep_blank_values=True)
        if parts.path=="/":
            return self.send(200,workspace())
        if parts.path=="/workspace":
            return self.send(200,workspace())
        if parts.path in ("/inbox","/chats"):
            return self.send(200,inbox(p))
        if parts.path=="/pipeline":
            return self.send(200,pipeline(p))
        if parts.path=="/analytics":
            return self.send(200,analytics())
        return super().do_GET()

    def do_POST(self):
        parts=urllib.parse.urlsplit(self.path)
        if parts.path not in ("/quick-stage","/sync"):
            return super().do_POST()
        if not self.valid_host():
            return self.send(403,"Неверный Host")
        if self.headers.get("Content-Type","").split(";")[0]!="application/x-www-form-urlencoded":
            return self.send(415,"Неверный Content-Type")
        try: count=int(self.headers.get("Content-Length","0"))
        except ValueError: return self.send(400,"Неверный запрос")
        if count<=0 or count>100000:
            return self.send(413,"Слишком большой запрос")
        d={k:v[0] for k,v in urllib.parse.parse_qs(
            self.rfile.read(count).decode("utf-8","replace"),keep_blank_values=True).items()}
        if not secrets.compare_digest(d.get("csrf",""),studio.CSRF):
            return self.send(403,"Недействительный токен")
        if parts.path=="/quick-stage":
            cid=d.get("chat_id","")[:200]
            st=d.get("stage","")
            if st not in studio.STATUSES or not studio.chat_record(cid):
                return self.send(400,"Некорректный диалог или этап")
            with studio.cx() as c:
                c.execute("""INSERT INTO notes(chat_id,stage,note,draft,updated) VALUES(?,?,?,?,?)
                    ON CONFLICT(chat_id) DO UPDATE SET stage=excluded.stage,updated=excluded.updated""",
                    (cid,st,"","",time.time()))
            return self.redirect("/inbox?id="+Q(cid)+"&scope=all")
        try:
            result=studio.sync_all()
            account_id=str(result.get("user_id") or "")
            if account_id:
                with studio.cx() as connection:
                    connection.execute("""INSERT INTO preferences(key,value) VALUES('avito_seller_id',?)
                        ON CONFLICT(key) DO UPDATE SET value=excluded.value""",(account_id,))
            n=enrich_all(account_id=account_id)
            return self.send(200,page("Синхронизация","workspace",
                 '<div class="card"><h2>Данные обновлены</h2><p>Чаты в текущей выдаче: '+
                 str(result["chats"])+'. Сопоставлены метаданные: '+str(n)+'.</p><p class="muted">'+
                 E(result.get("warning",""))+'</p><a href="/workspace" class="btn">К рабочему столу</a></div>'))
        except app.APIError as exc:
            return self.send(200,page("Проверка API","workspace",
                '<div class="card"><h2>Авито ответило ошибкой</h2><p>'+E(str(exc))+'</p>'
                '<a href="/settings" class="btn secondary">Настройки</a></div>'))


def ready():
    ensure()
    saved=studio.rows("SELECT value FROM preferences WHERE key='avito_seller_id'")
    account_id=saved[0]["value"] if saved else ""
    # Read-only derivation from already stored raw Avito responses, no external call.
    enrich_all(account_id)


def run():
    ready()
    server=studio.ThreadingHTTPServer(("127.0.0.1",8765),Handler)
    print("GPRO Avito AI "+VERSION+": http://127.0.0.1:8765")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__=="__main__":
    run()
