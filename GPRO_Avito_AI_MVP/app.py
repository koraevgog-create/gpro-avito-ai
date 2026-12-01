#!/usr/bin/env python3
"""GPRO Avito AI local MVP: read-only Avito API, notes and CSV export."""
import csv, io, json, os, secrets, sqlite3, time, urllib.error, urllib.parse, urllib.request, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from html import escape

BASE=Path(os.environ.get('LOCALAPPDATA') or (Path.home()/'.local'/'share'))/'GPRO'/'AvitoAI'
BASE.mkdir(parents=True,exist_ok=True)
DB=BASE/'gpro_local.sqlite3'
CFG=BASE/'credentials.local.json'
TOKEN=secrets.token_urlsafe(24)
API='https://api.avito.ru'

class APIError(Exception):
    def __init__(self,status,reason):
        self.status=status
        self.reason=reason
        super().__init__(f'{status}: {reason}')

class ClosingConnection(sqlite3.Connection):
    """Commit/rollback and close the database connection when leaving a with block.

    sqlite3.Connection's default __exit__ commits transactions but does NOT close
    the underlying file handle, which locks files on Windows during backups.
    """
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()

def conn():
    c=sqlite3.connect(DB,timeout=10,factory=ClosingConnection)
    c.row_factory=sqlite3.Row
    c.execute('CREATE TABLE IF NOT EXISTS items (id TEXT PRIMARY KEY, title TEXT, price TEXT, status TEXT, url TEXT, payload TEXT, updated REAL)')
    c.execute('CREATE TABLE IF NOT EXISTS chats (id TEXT PRIMARY KEY, item_id TEXT, title TEXT, last_text TEXT, unread INTEGER, payload TEXT, updated REAL)')
    c.execute('CREATE TABLE IF NOT EXISTS notes (chat_id TEXT PRIMARY KEY, stage TEXT, note TEXT, draft TEXT, updated REAL)')
    c.commit()
    return c

def credentials():
    if not CFG.exists(): return None
    try:
        v=json.loads(CFG.read_text('utf-8'))
        return v if v.get('client_id') and v.get('client_secret') else None
    except (ValueError,OSError):
        return None

def http_json(method,path,token=None,data=None,params=None,form=False):
    url=API+path
    if params: url+='?'+urllib.parse.urlencode(params)
    body=None
    headers={'Accept':'application/json','User-Agent':'GPRO-Avito-AI/0.2'}
    if token: headers['Authorization']='Bearer '+token
    if data is not None:
        if form:
            body=urllib.parse.urlencode(data).encode()
            headers['Content-Type']='application/x-www-form-urlencoded'
        else:
            body=json.dumps(data).encode()
            headers['Content-Type']='application/json'
    req=urllib.request.Request(url,data=body,headers=headers,method=method)
    try:
        with urllib.request.urlopen(req,timeout=20) as res:
            return json.loads(res.read().decode())
    except urllib.error.HTTPError as e:
        msg=e.read(1200).decode('utf-8','replace')
        try: msg=json.dumps(json.loads(msg),ensure_ascii=False)[:450]
        except Exception: msg=msg[:450]
        raise APIError(e.code,msg)
    except urllib.error.URLError as e:
        raise APIError(0,'Сеть: '+str(e.reason))

def get_token(cr):
    data=http_json('POST','/token/',data={'grant_type':'client_credentials','client_id':cr['client_id'],'client_secret':cr['client_secret']},form=True)
    if not data.get('access_token'): raise APIError(0,'API не вернул токен')
    return data['access_token']

def get_self(token):
    return http_json('GET','/core/v1/accounts/self',token)

def norm_item(o):
    return {'id':str(o.get('id') or o.get('item_id') or ''),
            'title':str(o.get('title') or 'Без названия'),
            'price':str(o.get('price') or ''),
            'status':str(o.get('status') or ''),
            'url':str(o.get('url') or '')}

def norm_chat(o):
    """Normalize Avito Messenger v2 chat without assuming a single response shape."""
    last=o.get('last_message') or {}
    context=o.get('context') or {}
    value=context.get('value') or {}
    item=o.get('item') or value
    users=o.get('users') or []
    user=o.get('user') or (users[0] if users else {})
    content=last.get('content') or {}
    text=content.get('text') if isinstance(content,dict) else ''
    if not text:
        text=last.get('text') or ''
    if not isinstance(text,str):
        text=str(text)
    title=item.get('title') or o.get('title') or 'Диалог'
    when=last.get('created') or o.get('updated') or last.get('created_at') or 0
    return {'id':str(o.get('id') or o.get('chat_id') or ''),
            'item_id':str(item.get('id') or o.get('item_id') or ''),
            'title':str(title),
            'client_name':str(user.get('name') or ''),
            'last_event':when,
            'last_text':text,
            'unread':int(o.get('unread_count') or o.get('unread') or 0)}

def demo():
    now=time.time()
    items=[{'id':'1001','title':'Аренда JBL PartyBox 320','price':'2000','status':'active','url':''},
           {'id':'1002','title':'Проведение Мафии и тимбилдинга','price':'2500','status':'active','url':''},
           {'id':'1003','title':'Ремонт ноутбуков','price':'1000','status':'active','url':''}]
    chats=[{'id':'d1','item_id':'1001','title':'Аренда JBL PartyBox 320','last_text':'Можно забрать колонку в субботу?','unread':1},
           {'id':'d2','item_id':'1002','title':'Проведение Мафии и тимбилдинга','last_text':'Сколько стоит провести игру для 12 человек?','unread':1}]
    with conn() as c:
        for x in items:
            c.execute('REPLACE INTO items VALUES (?,?,?,?,?,?,?)',(x['id'],x['title'],x['price'],x['status'],x['url'],json.dumps({'demo':True}),now))
        for x in chats:
            c.execute('REPLACE INTO chats VALUES (?,?,?,?,?,?,?)',(x['id'],x['item_id'],x['title'],x['last_text'],x['unread'],json.dumps({'demo':True}),now))
    return {'items':len(items),'chats':len(chats)}

def sync():
    cr=credentials()
    if not cr: raise APIError(0,'Сначала сохраните client_id и client_secret на своём компьютере')
    tok=get_token(cr)
    me=get_self(tok)
    uid=me.get('id') or me.get('user_id') or me.get('user',{}).get('id')
    now=time.time()
    info={'account':me.get('name') or me.get('email') or str(uid),'user_id':uid,'items':0,'chats':0,'warnings':[]}
    try:
        for page in range(1,4):
            v=http_json('GET','/core/v1/items',tok,params={'per_page':50,'page':page,'status':'active'})
            rows=v.get('resources') or v.get('items') or v.get('result',{}).get('items') or []
            if not isinstance(rows,list): break
            with conn() as c:
                for o in rows:
                    x=norm_item(o)
                    if not x['id']: continue
                    c.execute('REPLACE INTO items VALUES (?,?,?,?,?,?,?)',(x['id'],x['title'],x['price'],x['status'],x['url'],json.dumps(o,ensure_ascii=False),now))
                    info['items']+=1
            if len(rows)<50: break
    except APIError as e:
        info['warnings'].append('Объявления: '+str(e))
    if uid:
        try:
            v=http_json('GET',f'/messenger/v2/accounts/{urllib.parse.quote(str(uid),safe="")}/chats',tok,params={'limit':100,'offset':0})
            rows=v.get('chats') or v.get('resources') or []
            with conn() as c:
                for o in rows:
                    x=norm_chat(o)
                    if not x['id']: continue
                    c.execute('REPLACE INTO chats VALUES (?,?,?,?,?,?,?)',(x['id'],x['item_id'],x['title'],x['last_text'],x['unread'],json.dumps(o,ensure_ascii=False),now))
                    info['chats']+=1
        except APIError as e:
            info['warnings'].append('Сообщения: '+str(e)+' (проверьте доступ Messenger API)')
    else: info['warnings'].append('ID аккаунта не определён, синхронизация чатов пропущена')
    return info

def draft_for(title,msg):
    t=(title+' '+msg).lower()
    if any(w in t for w in ['мафи','бункер','тимбилдинг','кэшфлоу']):
        return 'Здравствуйте! Спасибо за интерес к играм. Подскажите дату, количество участников и где планируете мероприятие? Подберу формат и рассчитаю стоимость.'
    if any(w in t for w in ['аренд','partybox','jbl','колонк']):
        return 'Здравствуйте! На какую дату нужна колонка и на сколько суток? Проверю доступность и расскажу об условиях аренды.'
    if any(w in t for w in ['ремонт','ноутбук','компьютер']):
        return 'Здравствуйте! Напишите модель устройства и что именно не работает. Уточню детали и предложу диагностику.'
    return 'Здравствуйте! Спасибо за обращение. Подскажите, что именно вас интересует и когда вам удобно?'

STYLE="""<style>
*{box-sizing:border-box}body{margin:0;background:#08121f;color:#e8f1ff;font:15px system-ui,Arial,sans-serif}
a{color:#7ed9ff}header{padding:24px 6%;background:#102238;border-bottom:1px solid #22435b}
h1{margin:0;font-size:27px}small,.muted{color:#9ab2c8}
.wrap{max-width:1180px;margin:26px auto;padding:0 20px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:15px}
.card{background:#11263d;border:1px solid #23435b;border-radius:16px;padding:20px;margin:0 0 16px}
.metric{font-size:35px;font-weight:800;color:#66d5ff}
.btn{cursor:pointer;display:inline-block;background:#19a7da;color:#05121c;border:none;border-radius:10px;padding:11px 16px;font-weight:750;margin:4px;text-decoration:none}
.btn.secondary{background:#25425e;color:#eff8ff}
input,textarea,select{width:100%;padding:11px;border:1px solid #37617b;border-radius:9px;background:#071929;color:white;margin:6px 0 12px}
textarea{min-height:110px}table{width:100%;border-collapse:collapse}
td,th{text-align:left;padding:12px;border-bottom:1px solid #29415b;vertical-align:top}
th{color:#97b9d1}.warn{border-left:4px solid #fcbf63;padding:12px;background:#372920;border-radius:6px}
.ok{border-left:4px solid #30c59a;padding:12px;background:#123d36;border-radius:6px}
nav a{margin-right:18px}pre{white-space:pre-wrap;overflow-wrap:anywhere}
@media(max-width:700px){td,th{padding:8px;font-size:12px}h1{font-size:22px}}
</style>"""

def layout(body):
    return '<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>GPRO Avito AI</title>'+STYLE+'</head><body><header><h1>GPRO <span style="color:#67d8ff">Avito AI</span></h1><p class="muted">Локальная панель · без платного ИИ · только чтение данных Авито</p><nav><a href="/">Обзор</a><a href="/settings">Подключение</a><a href="/export">Экспорт CSV</a></nav></header><main class="wrap">'+body+'</main></body></html>'

def dashboard(message=''):
    with conn() as c:
        ni=c.execute('select count(*) from items').fetchone()[0]
        nc=c.execute('select count(*) from chats').fetchone()[0]
        nu=c.execute('select coalesce(sum(unread),0) from chats').fetchone()[0]
        items=c.execute('select * from items order by updated desc limit 60').fetchall()
        chats=c.execute('select * from chats order by unread desc,updated desc limit 60').fetchall()
    status='Ключи настроены локально' if credentials() else 'Ключи не настроены'
    content=f'<div class="card"><strong>{escape(status)}</strong><p class="muted">Синхронизация запускается вручную. Ответы клиентам автоматически не отправляются.</p><form method="post" action="/sync"><input type="hidden" name="csrf" value="{TOKEN}"><button class="btn">Синхронизировать Авито</button></form><form method="post" action="/demo"><input type="hidden" name="csrf" value="{TOKEN}"><button class="btn secondary">Загрузить демоданные</button></form></div>'
    if message: content+='<div class="ok">'+escape(message)+'</div>'
    content+=f'<section class="grid"><div class="card">Объявлений<div class="metric">{ni}</div></div><div class="card">Диалогов<div class="metric">{nc}</div></div><div class="card">Непрочитанных<div class="metric">{nu}</div></div></section>'
    content+='<div class="card"><h2>Диалоги</h2>'
    for row in chats:
        d=dict(row)
        with conn() as c:
            r=c.execute('select * from notes where chat_id=?',(d['id'],)).fetchone()
        note=r['note'] if r else ''
        draft=r['draft'] if r and r['draft'] else draft_for(d['title'],d['last_text'])
        stages=['Новый','В работе','Ожидает','Сделка','Закрыт']
        choices=''.join(f'<option value="{x}" {"selected" if r and r["stage"]==x else ""}>{x}</option>' for x in stages)
        content+=f'<details style="border-bottom:1px solid #27445d;padding:12px 0"><summary><b>{escape(d["title"])}</b> {("● "+str(d["unread"])) if d["unread"] else ""}<div class="muted">{escape(d["last_text"][:200])}</div></summary><p><small>Чат {escape(d["id"])}</small></p><form method="post" action="/save"><input type="hidden" name="csrf" value="{TOKEN}"><input type="hidden" name="chat_id" value="{escape(d["id"],quote=True)}"><label>Статус</label><select name="stage">{choices}</select><label>Заметка</label><textarea name="note">{escape(note or "")}</textarea><label>Черновик (не отправляется в Авито)</label><textarea name="draft">{escape(draft)}</textarea><button class="btn">Сохранить</button></form></details>'
    if not chats: content+='<p class="muted">Пока нет диалогов. Попробуйте деморежим или синхронизацию.</p>'
    content+='</div><div class="card"><h2>Объявления</h2><table><tr><th>Название</th><th>Цена</th><th>Статус</th></tr>'
    for r in items:
        title=escape(r['title'])
        url=r['url']
        if url.startswith('https://www.avito.ru/'):
            title=f'<a href="{escape(url,quote=True)}" rel="noopener" target="_blank">{title}</a>'
        content+=f'<tr><td>{title}</td><td>{escape(r["price"] or "—")}</td><td>{escape(r["status"] or "—")}</td></tr>'
    return layout(content+'</table></div>')

class Handler(BaseHTTPRequestHandler):
    def log_message(self,fmt,*args): pass
    def reply(self,code,body,ctype='text/html; charset=utf-8'):
        data=body.encode('utf-8') if isinstance(body,str) else body
        self.send_response(code)
        for k,v in [('Content-Type',ctype),('Content-Length',str(len(data))),('Cache-Control','no-store'),('X-Content-Type-Options','nosniff'),('X-Frame-Options','DENY'),('Content-Security-Policy',"default-src 'self' 'unsafe-inline'; frame-ancestors 'none'")]:
            self.send_header(k,v)
        self.end_headers()
        self.wfile.write(data)
    def redirect(self,path):
        self.send_response(303)
        self.send_header('Location',path)
        self.end_headers()
    def do_GET(self):
        path=urllib.parse.urlsplit(self.path).path
        if path=='/': return self.reply(200,dashboard())
        if path=='/settings':
            exists=credentials() is not None
            b=f'<div class="card"><h2>Подключение Авито</h2><p>{"Ключи сохранены на этом ПК" if exists else "Ключей пока нет"}</p><p class="warn">Используйте только новый client_secret. Старый секрет был показан на скриншоте и должен быть отозван. Никогда не загружайте секреты в GitHub.</p><form method="post" action="/credentials"><input type="hidden" name="csrf" value="{TOKEN}"><label>Client ID</label><input name="client_id" autocomplete="off" required><label>Client Secret</label><input name="client_secret" type="password" autocomplete="new-password" required><button class="btn">Сохранить на этом ПК</button></form><p class="muted">Секрет хранится локально без шифрования в профиле Windows; не используйте на общем ПК.</p></div>'
            return self.reply(200,layout(b))
        if path=='/export':
            with conn() as c:
                rows=c.execute('SELECT chats.id, chats.item_id, chats.title, chats.last_text, chats.unread, coalesce(notes.stage,"Новый") stage, coalesce(notes.note,"") note, coalesce(notes.draft,"") draft FROM chats LEFT JOIN notes ON chats.id=notes.chat_id').fetchall()
            buf=io.StringIO()
            w=csv.writer(buf,delimiter=';')
            w.writerow(['chat_id','item_id','объявление','последнее_сообщение','непрочитано','статус','заметка','черновик'])
            w.writerows([list(r) for r in rows])
            data=('\ufeff'+buf.getvalue()).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type','text/csv; charset=utf-8')
            self.send_header('Content-Disposition','attachment; filename="gpro_chats.csv"')
            self.send_header('Content-Length',str(len(data)))
            self.send_header('Cache-Control','no-store')
            self.end_headers()
            self.wfile.write(data)
            return
        return self.reply(404,layout('<p>Не найдено.</p>'))
    def do_POST(self):
        if self.headers.get('Content-Type','').split(';')[0]!='application/x-www-form-urlencoded':
            return self.reply(415,'Неверный формат')
        n=int(self.headers.get('Content-Length','0'))
        if n>100000: return self.reply(413,'Слишком большой запрос')
        data=urllib.parse.parse_qs(self.rfile.read(n).decode('utf-8','replace'))
        get=lambda k:data.get(k,[''])[0]
        if get('csrf')!=TOKEN: return self.reply(403,'Неверный токен')
        if self.path=='/credentials':
            v={'client_id':get('client_id').strip(),'client_secret':get('client_secret').strip()}
            if not all(v.values()): return self.reply(400,'Заполните поля')
            CFG.write_text(json.dumps(v,ensure_ascii=False),encoding='utf-8')
            try: os.chmod(CFG,0o600)
            except OSError: pass
            return self.redirect('/settings')
        if self.path=='/demo':
            demo()
            return self.redirect('/')
        if self.path=='/sync':
            try:
                r=sync()
                msg=f'Аккаунт: {r["account"]}. Объявлений: {r["items"]}, чатов: {r["chats"]}. '+'; '.join(r['warnings'])
                return self.reply(200,dashboard(msg))
            except APIError as e:
                return self.reply(200,layout('<div class="card"><h2>Ответ Авито API</h2><div class="warn">'+escape(str(e))+'</div><p>401 — ключи/токен; 403 — чаще всего недостаточно прав или нет тарифа; 429 — лимит запросов.</p><a class="btn" href="/">Назад</a></div>'))
        if self.path=='/save':
            cid=get('chat_id')
            if not cid or len(cid)>200: return self.reply(400,'Неверный ID')
            with conn() as c:
                c.execute('REPLACE INTO notes VALUES (?,?,?,?,?)',(cid,get('stage')[:50],get('note')[:20000],get('draft')[:20000],time.time()))
            return self.redirect('/')
        return self.reply(404,'Не найдено')

def run():
    conn().close()
    server=ThreadingHTTPServer(('127.0.0.1',8765),Handler)
    print('GPRO Avito AI: http://127.0.0.1:8765')
    try: webbrowser.open('http://127.0.0.1:8765')
    except Exception: pass
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()

if __name__=='__main__': run()
