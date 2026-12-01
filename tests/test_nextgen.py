"""v0.5 regression tests: metadata, time, local data migration, UI routes, stage preservation."""
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from pathlib import Path
from contextlib import closing

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/"GPRO_Avito_AI_MVP"))
import app
import studio
import nextgen


class NextgenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        path=Path(cls.tmp.name)
        app.BASE=path
        app.DB=path/"gpro_local.sqlite3"
        app.CFG=path/"credentials.local.json"
        studio.BASE=path
        studio.DB=app.DB
        studio.BACKUPS=path/"backups"
        studio.BACKUPS.mkdir(parents=True,exist_ok=True)
        nextgen.ready()
        app.demo()
        cls.server=studio.ThreadingHTTPServer(("127.0.0.1",0),nextgen.Handler)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True)
        cls.thread.start()
        cls.url="http://127.0.0.1:"+str(cls.server.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)
        cls.tmp.cleanup()

    def get(self,path):
        with urllib.request.urlopen(self.url+path,timeout=10) as r:
            return r.read().decode("utf-8")

    def post(self,path,data):
        d={"csrf":studio.CSRF}
        d.update(data)
        req=urllib.request.Request(self.url+path,data=urllib.parse.urlencode(d).encode(),
                                   headers={"Content-Type":"application/x-www-form-urlencoded"},method="POST")
        with urllib.request.urlopen(req,timeout=10) as r:
            return r.read().decode("utf-8")

    def test_01_pages(self):
        for url in ("/","/workspace","/inbox?scope=all","/chats","/pipeline","/analytics"):
            body=self.get(url)
            self.assertIn("0.5.0",body)
            self.assertIn("GPRO",body)

    def test_02_extract_actual_context(self):
        raw={"id":"customer-chat","context":{"type":"item","value":{"id":481,"title":"Аренда PartyBox"}},
             "users":[{"id":123,"name":"Продавец"},{"id":345,"name":"Анна"}],
             "last_message":{"text":"Можно завтра?","created":1733040000},"updated":1733050000}
        m=nextgen.extract(raw,"123")
        self.assertEqual(m["buyer_name"],"Анна")
        self.assertEqual(m["listing_id"],"481")
        self.assertEqual(m["inferred_category"],"Аренда")
        self.assertEqual(m["event_time"],1733040000)
        self.assertEqual(nextgen.extract(raw)["buyer_name"],"")

    def test_03_unknown_timestamp_not_new(self):
        self.assertEqual(nextgen.as_epoch(None),0)
        self.assertEqual(nextgen.as_epoch("broken"),0)
        self.assertEqual(nextgen.freshness({"event_time":0})[0],"Дата неизвестна")
        self.assertEqual(nextgen.as_epoch("2026-01-01T10:00:00+00:00"),1767261600)

    def test_04_enrich_stored_avito_payload_without_notes_loss(self):
        studio.save_chat({"chat_id":"d1","stage":"В работе","note":"Перезвонить","draft":"Черновик",
                          "client_name":"Моё имя","category":"Аренда"})
        raw={"users":[{"id":100,"name":"Продавец"},{"id":101,"name":"Покупатель"}],
             "context":{"value":{"id":1001,"title":"Аренда колонки"}},
             "last_message":{"created":1733040000,"text":"Цена?"}}
        with studio.cx() as c:
            c.execute("UPDATE chats SET payload=? WHERE id='d1'",(json.dumps(raw,ensure_ascii=False),))
        self.assertGreater(nextgen.enrich_all(account_id="100"),0)
        fetched=next(x for x in nextgen.data_set(scope="all") if x["id"]=="d1")
        self.assertEqual(fetched["buyer_name"],"Покупатель")
        self.assertEqual(fetched["event_time"],1733040000)
        self.assertEqual(fetched["client_name"],"Моё имя")
        self.assertEqual(fetched["stage"],"В работе")
        self.assertEqual(fetched["note"],"Перезвонить")
        self.assertNotIn("d1", [x["id"] for x in nextgen.data_set(scope="recent")])
        with closing(sqlite3.connect(app.DB)) as c:
            self.assertEqual(c.execute("SELECT note FROM notes WHERE chat_id='d1'").fetchone()[0],"Перезвонить")

    def test_05_quick_stage_preserves_existing_notes(self):
        self.post("/quick-stage",{"chat_id":"d1","stage":"Ожидает клиента"})
        fetched=studio.chat_record("d1")
        self.assertEqual(fetched["stage"],"Ожидает клиента")
        self.assertEqual(fetched["note"],"Перезвонить")
        self.assertEqual(fetched["draft"],"Черновик")

    def test_06_html_escape_untrusted_avito_names(self):
        raw={"users":[{"name":"<script>alert(1)</script>"}],
             "context":{"value":{"title":"<img src=x onerror=alert(1)>"}},
             "last_message":{"created":1733040000}}
        with studio.cx() as c:
            c.execute("UPDATE chats SET payload=? WHERE id='d2'",(json.dumps(raw),))
        nextgen.enrich_all()
        html=self.get("/inbox?scope=all")
        self.assertIn("&lt;script&gt;",html)
        self.assertNotIn("<script>alert(1)</script>",html)

    def test_07_health_and_previous_route(self):
        for path in ("/health","/data","/tasks","/settings","/assist"):
            self.assertIn("GPRO",self.get(path))


if __name__=="__main__":
    unittest.main()
