#!/usr/bin/env python3
"""GPRO Avito AI 0.4.0 — extended offline CRM experience.

Extension layer kept separate from studio.py so 0.3 data and API remain compatible.
No paid AI dependency, no outbound messages, no background processing.
"""
import datetime as dt
import html
import json
import re
import secrets
import sqlite3
import time
import urllib.parse
from collections import Counter

import studio as base
import vault

VERSION="0.4.0"
vault.install(base.app)
E=base.val
Q=urllib.parse.quote

EXTRA_CSS=r"""
/* GPRO product system */
:root{--bg:#08111c;--panel:#112337;--panel2:#172e46;--line:#2c435b;--cyan:#65c9f5;--green:#4ad3a9}
body{background:radial-gradient(ellipse at 82% -7%,#173a50 0,transparent 39%),var(--bg)}
.shell{grid-template-columns:244px minmax(0,1fr)}
aside{background:linear-gradient(180deg,#0f2436,#0b1725)}
.logo{font-size:23px}
.card{box-shadow:0 12px 32px #00000012;transition:border-color .15s}
.card:hover{border-color:#35566e}
.btn{transition:filter .15s,transform .15s}.btn:active{transform:translateY(1px)}
.btn:focus-visible,a:focus-visible{outline:2px solid #65c9f5;outline-offset:3px}
a.rowlink:hover{border-color:#64bbdc;transform:translateY(-1px)}
table tr:hover td{background:#1b334833}
.hero{background:linear-gradient(118deg,#113e54,#142840 65%,#102139);padding:24px;
  border:1px solid #37617a;border-radius:20px;margin-bottom:20px}
.hero h2{font-size:22px;margin:0 0 7px;letter-spacing:-.3px}
.hero p{color:#bed7e7;margin:4px 0}
.statmini{display:flex;align-items:center;gap:8px;color:#acc7d7;font-size:12px}
.dot{width:7px;height:7px;border-radius:50%;display:inline-block;background:var(--green)}
.kanban{display:grid;grid-template-columns:repeat(4,minmax(230px,1fr));gap:13px;overflow-x:auto;padding-bottom:14px}
.lane{background:#102337;border:1px solid #28465c;border-radius:15px;min-height:320px;padding:12px}
.lanehead{display:flex;align-items:center;justify-content:space-between;margin-bottom:15px;gap:8px}
.lanecard{display:block;color:#eaf3ff;text-decoration:none;background:#1a344b;padding:13px;border:1px solid #31516b;
  border-radius:12px;margin:9px 0}
.lanecard:hover{text-decoration:none;border-color:#70bee2;background:#21405b}
.lanecard small{display:block;margin-top:8px}
.shortcut{display:inline-block;padding:1px 5px;border:1px solid #4b6376;border-radius:5px;font-size:11px;color:#b9d1e1}
.progressline{height:8px;border-radius:9px;background:#1a344c;overflow:hidden}
.progressline>i{display:block;height:100%;background:#50c4e6}
.hint{background:#142c44;border-left:3px solid #5cccf4;padding:11px 13px;border-radius:8px;margin:9px 0}
.hint strong{color:#f3f8ff}.hint small{display:block;margin-top:4px}
.tag{background:#294058;padding:3px 8px;border-radius:16px;display:inline-block;font-size:11px;color:#d0e7f6}
.secondarytext{font-size:12px;color:#93acbf}
.actions{display:flex;gap:9px;flex-wrap:wrap}
.captionrow{display:flex;gap:10px;justify-content:space-between;align-items:center;flex-wrap:wrap}
@media(max-width:1300px){.kanban{grid-template-columns:repeat(4,260px)}}
@media(max-width:700px){.shell{grid-template-columns:1fr}.kanban{grid-template-columns:repeat(4,245px)}.hero{padding:16px}}
"""

base.CSS += EXTRA_CSS
old_page = base.page

def page(title, section, content, notice=""):
    """Use central page, extend navigation without rewriting original 0.3 renderer."""
    html_text=old_page(title,section,content,notice)
    html_text=html_text.replace('DESKTOP CRM · версия 0.3.0', 'DESKTOP CRM · версия 0.4.0')
    html_text=html_text.replace('<a href="/items" class=', '<a href="/items" class=')  # preserve existing
    tab='<a href="/pipeline" class="'+('active' if section=="pipeline" else "")+'">Доска сделок</a>'
    html_text=html_text.replace('<a href="/tasks"',tab+'<a href="/tasks"',1)
    tab2='<a href="/assist" class="'+('active' if section=="assist" else "")+'">Помощник</a>'
    html_text=html_text.replace('<a href="/analytics"',tab2+'<a href="/analytics"',1)
    tab3='<a href="/health" class="'+('active' if section=="health" else "")+'">Диагностика</a>'
    html_text=html_text.replace('<a href="/data"',tab3+'<a href="/data"',1)
    html_text=html_text.replace('<title>'+E(title)+' — GPRO Avito AI','<title>'+E(title)+' — GPRO Avito AI')
    # Self-contained UI enhancement. No external JS/CDN or network requests.
    extra = """<style>
    #quicknav{display:none;position:fixed;inset:0;z-index:99;background:#05121bbb;align-items:flex-start;justify-content:center;padding-top:min(18vh,130px)}
    #quicknav.show{display:flex}
    #quicknav .dialog{width:min(580px,94vw);background:#142c43;border:1px solid #47718c;border-radius:18px;padding:20px;box-shadow:0 24px 80px #0009}
    #quicknav a{display:block;color:#e5f4ff;padding:11px 12px;border-radius:9px;font-weight:650}
    #quicknav a:focus,#quicknav a:hover{background:#27516e;text-decoration:none}
    #quicknav input{margin-bottom:11px}
    .kbd-label{cursor:pointer;border:1px solid #456581;border-radius:8px;color:#bfdfef;padding:5px 9px;font-size:12px}
    </style>
    <div id="quicknav" role="dialog" aria-modal="true" aria-label="Быстрый переход">
      <div class="dialog"><div class="captionrow"><strong>Быстрый переход</strong><small>Esc — закрыть</small></div>
      <input id="quickquery" class="field" placeholder="Начните вводить название раздела..." aria-label="Поиск раздела">
      <div id="quicklinks">
        <a href="/">Обзор</a><a href="/chats">Диалоги</a><a href="/pipeline">Доска сделок</a>
        <a href="/assist">Помощник</a><a href="/tasks">Задачи</a><a href="/analytics">Аналитика</a>
        <a href="/items">Объявления</a><a href="/health">Диагностика</a><a href="/data">Резервные копии</a>
      </div></div></div>
    <script>
    (function(){
      const modal=document.getElementById('quicknav');
      const input=document.getElementById('quickquery');
      const links=Array.from(document.querySelectorAll('#quicklinks a'));
      function toggle(on){modal.classList.toggle('show',on);if(on){input.value='';filter();input.focus();}}
      function filter(){const q=input.value.toLocaleLowerCase('ru').trim();
        links.forEach(a=>a.hidden=!a.textContent.toLocaleLowerCase('ru').includes(q));}
      document.addEventListener('keydown',function(e){
        if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();toggle(!modal.classList.contains('show'));}
        if(e.key==='Escape'){toggle(false);}
        if(e.key==='Enter'&&modal.classList.contains('show')&&document.activeElement===input){
          const first=links.find(a=>!a.hidden);if(first)window.location.assign(first.href);
        }
      });
      input.addEventListener('input',filter);
      modal.addEventListener('click',e=>{if(e.target===modal)toggle(false);});
    })();
    </script>"""
    html_text=html_text.replace('</body></html>',extra+'</body></html>')
    return html_text

base.page=page


def ensure():
    with base.cx() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS templates
        (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, category TEXT NOT NULL,
         body TEXT NOT NULL, updated REAL NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS preferences
        (key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_crm_followup ON crm(followup)")
        existing=c.execute("SELECT COUNT(*) FROM templates").fetchone()[0]
        if not existing:
            ts=time.time()
            data=[
                ("Первое обращение","Универсальные","Здравствуйте! Спасибо за обращение. Подскажите, пожалуйста, подробности и удобное время?"),
                ("Бронирование аренды","Аренда","Здравствуйте! На какую дату, срок и время вам требуется оборудование? Проверю доступность и сообщу условия."),
                ("Проведение игры","Мероприятия","Здравствуйте! Подскажите, дату, количество участников, место проведения и формат мероприятия. Подберу игру и рассчитаю стоимость."),
                ("Диагностика устройства","Компьютерный сервис","Здравствуйте! Уточните модель устройства, симптомы неисправности и что уже пробовали сделать. Предложу дальнейшие действия."),
                ("Бизнес-план и соцконтракт","Бизнес","Здравствуйте! Расскажите, какой бизнес планируете открыть и в каком городе. Уточним требования и необходимые документы."),
                ("Повторный контакт","Универсальные","Здравствуйте! Возвращаюсь к нашему обсуждению. Подскажите, ваш вопрос ещё актуален?"),
                ("Запрос отзыва","Универсальные","Здравствуйте! Благодарю за обращение. Если всё понравилось, буду рад вашему честному отзыву об услуге."),
            ]
            c.executemany("INSERT INTO templates(title,category,body,updated) VALUES(?,?,?,?)",
                          [(a,b,t,ts) for a,b,t in data])


def local_insights(chat):
    """Explainable rule-based prioritization; does not use a language model."""
    hints=[]
    msg=(chat.get("last_text") or "").lower()
    note=(chat.get("note") or "").lower()
    today=dt.date.today()
    if chat.get("unread",0):
        hints.append(("Новый ответ нужен","В чате есть непрочитанные сообщения. Приоритизируй ответ.",3))
    if chat.get("priority")=="Срочный":
        hints.append(("Приоритет: срочно","Клиент отмечен как срочный — проверь договорённости.",3))
    follow=(chat.get("followup") or "")[:10]
    try:
        if follow and dt.date.fromisoformat(follow)<today and chat.get("stage") not in ("Закрыт","Неактуально"):
            hints.append(("Просрочен контакт","Назначенная дата повторного контакта уже прошла.",3))
        elif follow and dt.date.fromisoformat(follow)==today:
            hints.append(("Контакт сегодня","Сегодня назначен повторный контакт с клиентом.",2))
    except ValueError:
        pass
    if chat.get("stage")=="Новый":
        hints.append(("Квалифицируй заявку","Уточни потребность, срок, бюджет и следующий шаг.",1))
    signals=[
        (("сколько", "цена", "стоимост","почем"), "Есть вопрос о цене",
         "Ответь конкретно по тарифу или уточни параметры расчёта."),
        (("сегодня","завтра","срочно","сейчас"), "Возможная срочность",
         "Уточни точную дату и время, чтобы не потерять заказ."),
        (("суббот","воскрес","дата","бронь","заброниров"), "Проверь календарь",
         "Уточни дату и доступность, прежде чем обещать бронирование."),
        (("адрес","куда","выезд","доставк"), "Вопрос о логистике",
         "Уточни место, время и условия выезда или доставки."),
    ]
    for words,title,explain in signals:
        if any(w in msg for w in words):
            hints.append((title,explain,2))
    if not chat.get("client_name"):
        hints.append(("Персонализация","Можно уточнить имя клиента и сохранить в карточке.",1))
    if not chat.get("category"):
        hints.append(("Классификация","Укажи направление услуги для корректной аналитики.",1))
    return sorted(hints,key=lambda x:-x[2])[:6]


def suggested_text(chat):
    """Recommender using editable templates, no remote inference or automatic sending."""
    title=(chat.get("title") or "").lower()
    category=(chat.get("category") or "").lower()
    message=(chat.get("last_text") or "").lower()
    combined=title+" "+category
    intent=""
    for keys,target in [
        (("мафи","бункер","тимбилдинг","cashflow","игр"),"Мероприятия"),
        (("ремонт","ноутбук","компьютер","windows"),"Компьютерный сервис"),
        (("соцконтракт","бизнес-план","субсид","поддержк"),"Бизнес"),
        (("аренд","колонк","partybox","палатк","сапборд"),"Аренда")
    ]:
        if any(k in combined for k in keys):
            intent=target
            break
    if chat.get("stage")=="Ожидает клиента" and chat.get("followup"):
        target="Повторный контакт"
        matches=base.rows("SELECT * FROM templates WHERE title=? LIMIT 1",(target,))
    else:
        matches=base.rows("SELECT * FROM templates WHERE category=? ORDER BY id LIMIT 1",(intent,))
    if matches:
        raw=matches[0]["body"]
    else:
        raw=base.app.draft_for(chat.get("title") or "",chat.get("last_text") or "")
    name=(chat.get("client_name") or "").strip().split(" ")[0]
    if name and len(name)<40 and re.match(r"^[А-Яа-яЁёA-Za-z\-]+$",name):
        raw=re.sub(r"^Здравствуйте!",f"Здравствуйте, {name}!",raw)
    return raw, intent or "Универсальные"


def pipeline():
    chats=base.visible_chats(limit=2000)
    lanes=[
        ("Новый","Новые обращения"),
        ("В работе","В работе"),
        ("Ожидает клиента","Ждём клиента"),
        ("Ожидает меня","Мой следующий шаг"),
        ("Сделка","Сделка"),
        ("Закрыт","Закрыто"),
        ("Неактуально","Неактуально")
    ]
    cols=[]
    for key,label in lanes:
        subset=[c for c in chats if c["stage"]==key]
        cards=""
        for c in subset[:80]:
            hint=local_insights(c)
            priority=('<span class="pill hot">Срочный</span>' if c["priority"]=="Срочный" else "")
            cards+=f'<a class="lanecard" href="/chat?id={Q(c["id"])}"><strong>{E(c["client_name"] or c["title"])}</strong><div class="secondarytext">{E(c["last_text"][:105])}</div><small>{E(c["category"] or "Без направления")} {priority}</small>{("<div class=tag>"+E(hint[0][0])+"</div>") if hint else ""}</a>'
        if len(subset)>80:
            cards+='<p class="help">Показаны первые 80 карточек. Остальные — в разделе «Диалоги».</p>'
        cols.append(f'<section class="lane"><div class="lanehead"><strong>{E(label)}</strong><span class="pill">{len(subset)}</span></div>{cards or "<p class=muted>Пока пусто.</p>"}</section>')
    lead=sum(1 for c in chats if c["stage"] not in ("Закрыт","Неактуально","Сделка"))
    body=f'<div class="hero"><h2>Путь клиента — от первого сообщения до сделки</h2><p>Открытых обращений: <b>{lead}</b> · Сделки: <b>{sum(c["stage"]=="Сделка" for c in chats)}</b></p>'
    body+='<p class="help">Нажми карточку, измени статус и сохрани. Карточка автоматически появится в нужной колонке. Перетаскивание пока не включено.</p></div>'
    body+='<div class="kanban">'+''.join(cols)+'</div>'
    return page("Доска сделок","pipeline",body)


def assist(params):
    q=(params.get("q",[""])[0] or "").strip()[:100]
    chats=base.visible_chats(search=q,limit=120)
    templates=base.rows("SELECT * FROM templates ORDER BY category,title")
    opts='<option value="">Выбрать чат...</option>'
    for ch in chats:
        opts+=f'<option value="{E(ch["id"])}">{E((ch["client_name"] or ch["title"])[:68])}</option>'
    body='<div class="hero"><h2>Умный помощник без платного ИИ</h2><p>Анализирует признаки срочности и напоминает о следующем действии. Отвечает по вашим шаблонам.</p><p class="help">Алгоритм основан на простых правилах. Он не понимает сообщения как GPT и может ошибаться. Ничего не отправляет в Авито самостоятельно.</p></div>'
    body+='<div class="cols"><div><div class="card"><h2>Где требуется внимание</h2>'
    ranked=[]
    for c in chats:
        hints=local_insights(c)
        score=sum(h[2] for h in hints)
        if hints and c["stage"] not in ("Закрыт","Неактуально"):
            ranked.append((score,c,hints))
    ranked.sort(key=lambda t:(-t[0],-t[1].get("unread",0)))
    for score,c,hints in ranked[:16]:
        body+=f'<a href="/chat?id={Q(c["id"])}" class="rowlink"><div class="captionrow"><strong>{E(c["client_name"] or c["title"])}</strong><span class="pill">{score} баллов</span></div>'
        body+=f'<p class="secondarytext">{E(c["last_text"][:130])}</p>'
        body+=''.join(f'<span class="tag">{E(h[0])}</span> ' for h in hints[:3])
        body+='</a>'
    if not ranked:
        body+='<p class="muted">Срочных подсказок нет. Для демонстрации можно загрузить демоданные.</p>'
    body+='</div></div><div><div class="card"><h2>Создать черновик по карточке</h2><p class="help">Генерация локальная и бесплатная. Черновик сохранится в CRM и не будет отправлен.</p>'
    body+=base.form("/suggest",'<label>Выбрать клиента</label><select class="field" name="chat_id" required>'+opts+'</select>',
                    "Сформировать черновик")+'</div>'
    body+='<div class="card"><div class="captionrow"><h2>Библиотека шаблонов</h2><span class="pill">'+str(len(templates))+' шт.</span></div>'
    for t in templates:
        body+=f'<details><summary><strong>{E(t["title"])}</strong> <span class="tag">{E(t["category"])}</span></summary><p>{E(t["body"])}</p>'
        body+=base.form("/delete-template",f'<input type="hidden" name="id" value="{t["id"]}">',"Удалить шаблон","secondary")+'</details>'
    body+='</div><div class="card"><h2>Добавить свой шаблон</h2>'
    body+=base.form("/add-template",'<label>Название</label><input class="field" name="title" maxlength="120" required>'
        '<label>Направление</label><select class="field" name="category"><option>Универсальные</option><option>Аренда</option>'
        '<option>Мероприятия</option><option>Бизнес</option><option>Компьютерный сервис</option></select>'
        '<label>Текст сообщения</label><textarea class="field" name="body" required maxlength="5000"></textarea>',
        "Добавить")+'</div></div></div>'
    return page("Локальный помощник","assist",body)


def health():
    with base.cx() as c:
        checks=c.execute("PRAGMA integrity_check").fetchone()[0]
        size=base.DB.stat().st_size if base.DB.exists() else 0
        version=c.execute("PRAGMA user_version").fetchone()[0]
        stats={
            "items": c.execute("SELECT count(*) FROM items").fetchone()[0],
            "chats": c.execute("SELECT count(*) FROM chats").fetchone()[0],
            "messages": c.execute("SELECT count(*) FROM messages").fetchone()[0],
            "todos": c.execute("SELECT count(*) FROM todos").fetchone()[0]
        }
    archives=sorted(base.BACKUPS.glob("gpro_data_*.sqlite3"),reverse=True)
    bsize=sum(x.stat().st_size for x in archives)
    latest=archives[0] if archives else None
    status=checks=="ok"
    content=f'<div class="hero"><h2>{"База данных исправна" if status else "Требуется проверка базы"}</h2><p>Проверка целостности SQLite: <b>{E(checks)}</b></p></div>'
    content+=f'<div class="grid"><div class="card"><small>Размер базы</small><div class="kpi">{size/1024/1024:.1f} МБ</div></div>'
    content+=f'<div class="card"><small>Резервных копий</small><div class="kpi">{len(archives)}</div></div>'
    content+=f'<div class="card"><small>Архив копий</small><div class="kpi">{bsize/1024/1024:.1f} МБ</div></div>'
    content+=f'<div class="card"><small>Сообщений сохранено</small><div class="kpi">{stats["messages"]}</div></div></div>'
    content+='<div class="cols"><div class="card"><h2>Хранение</h2><p>Папка базы: <code>'+E(str(base.DB))+'</code></p>'
    content+='<p>Последняя копия: <b>'+E(latest.name if latest else "нет")+'</b></p>'
    content+='<p class="help">Копии находятся на том же диске. Для защиты от поломки компьютера регулярно скачивай копию на другой накопитель.</p>'
    content+='<a href="/download-backup" class="btn">Скачать копию</a></div>'
    content+='<div class="card"><h2>Статус функций</h2>'
    for title,desc in [
        ("Хранение после перезапуска","Да, SQLite в профиле Windows."),
        ("Синхронизация","Ручной запуск и постраничное чтение API."),
        ("Ответы клиентам","Только черновики. Автоотправки нет."),
        ("Генеративный ИИ","Не подключён: расходов на OpenAI API нет."),
        ("Резервирование","До 14 последних ежедневных копий на этом ПК."),
    ]:
        content+f'<div class="statrow"><span>{E(title)}</span><small>{E(desc)}</small></div>'
    content+='</div></div>'
    return page("Диагностика","health",content)


old_chat = base.chat_page

def chat_page(params):
    cid=params.get("id",[""])[0]
    chat=base.chat_record(cid)
    output=old_chat(params)
    if not chat:
        return output
    hints=local_insights(chat)
    text,intent=suggested_text(chat)
    insights='<div class="card"><div class="captionrow"><h2>Подсказки по обращению</h2><span class="tag">Локальная логика</span></div>'
    if hints:
        for title,desc,rank in hints:
            insights+=f'<div class="hint"><strong>{E(title)}</strong><small>{E(desc)}</small></div>'
    else:
        insights+='<p class="muted">Критичных сигналов пока нет.</p>'
    insights+='<p class="secondarytext">Предлагаемое направление: '+E(intent)+'</p>'
    insights+='<p class="help">Сохранение черновика не отправляет сообщение клиенту.</p>'
    insights+=base.form("/suggest",f'<input type="hidden" name="chat_id" value="{E(cid)}">','Подобрать черновик','secondary')
    insights+='</div>'
    # Append before end of main, retain existing chat card and all editable fields.
    # Base page already injects the Ctrl+K palette after closing main and shell.
    # Insert before that boundary, not at the very end of the document.
    if '</main></div><style>' in output:
        return output.replace('</main></div><style>',insights+'</main></div><style>',1)
    return output.replace('</main></div></body></html>',insights+'</main></div></body></html>',1)


# Preserve studio.chat_page for existing v0.3 integrations and unit tests.
# The enhanced page is routed only through the pro.Handler below.

old_settings = base.settings
def settings_page():
    content = old_settings()
    if vault.os.name == "nt":
        content = content.replace(
            "Пароль хранится в локальном файле профиля Windows в исходном формате. Для работы на общем компьютере рекомендуем отдельный защищённый профиль Windows.",
            "Новые ключи сохраняются зашифрованными средствами Windows DPAPI и привязаны к текущей учётной записи Windows. Если в ранней версии был обычный JSON, он переносится в зашифрованное хранилище при первом обращении к ключам.")
    return content
base.settings = settings_page


class Handler(base.Handler):
    def do_GET(self):
        path=urllib.parse.urlsplit(self.path).path
        if not self.valid_host():
            return self.send(403,"Неверный Host")
        params=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query,keep_blank_values=True)
        if path=="/chat":
            return self.send(200,chat_page(params))
        if path=="/pipeline":
            return self.send(200,pipeline())
        if path=="/assist":
            return self.send(200,assist(params))
        if path=="/health":
            return self.send(200,health())
        if path=="/favicon.ico":
            return self.send(204,b"","image/x-icon")
        return super().do_GET()

    def do_POST(self):
        path=urllib.parse.urlsplit(self.path).path
        if path not in ("/suggest","/add-template","/delete-template","/credentials"):
            return super().do_POST()
        if not self.valid_host():
            return self.send(403,"Неверный Host")
        if self.headers.get("Content-Type","").split(";")[0]!="application/x-www-form-urlencoded":
            return self.send(415,"Неверный Content-Type")
        try:
            n=int(self.headers.get("Content-Length","0"))
        except ValueError:
            return self.send(400,"Неверная длина запроса")
        if n<0 or n>100000:
            return self.send(413,"Запрос слишком большой")
        d={k:v[0] for k,v in urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8","replace"),
                                                   keep_blank_values=True).items()}
        if not secrets.compare_digest(d.get("csrf",""),base.CSRF):
            return self.send(403,"CSRF token rejected")
        try:
            if path=="/credentials":
                vault.store(base.app,{"client_id":d.get("client_id",""),"client_secret":d.get("client_secret","")})
                return self.redirect("/settings")
            if path=="/suggest":
                cid=(d.get("chat_id") or "")[:200]
                chat=base.chat_record(cid)
                if not chat:
                    raise ValueError("Диалог не найден")
                suggestion,_=suggested_text(chat)
                with base.cx() as c:
                    c.execute("""INSERT INTO notes(chat_id,stage,note,draft,updated) VALUES(?,?,?,?,?)
                    ON CONFLICT(chat_id) DO UPDATE SET draft=excluded.draft,updated=excluded.updated""",
                    (cid,chat["stage"],chat["note"],suggestion,time.time()))
                return self.redirect("/chat?id="+Q(cid))
            if path=="/add-template":
                title=d.get("title","").strip()[:120]
                category=d.get("category","Универсальные").strip()[:80]
                body=d.get("body","").strip()[:5000]
                if not title or not body:
                    raise ValueError("Укажи название и текст шаблона")
                with base.cx() as c:
                    c.execute("INSERT INTO templates(title,category,body,updated) VALUES(?,?,?,?)",
                              (title,category,body,time.time()))
                return self.redirect("/assist")
            if path=="/delete-template":
                tid=int(d.get("id") or 0)
                with base.cx() as c:
                    c.execute("DELETE FROM templates WHERE id=?",(tid,))
                return self.redirect("/assist")
        except (ValueError,TypeError) as exc:
            return self.send(400,page("Ошибка ввода","",'<p>'+E(str(exc))+'</p>'))
        return self.send(404,"Не найдено")


def ready():
    base.ready()
    ensure()


def run():
    ready()
    server=base.ThreadingHTTPServer(("127.0.0.1",8765),Handler)
    print("GPRO Avito AI "+VERSION+": http://127.0.0.1:8765")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__=="__main__":
    run()
