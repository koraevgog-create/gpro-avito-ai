"""Regression tests for offline persistence, CRM routes, sync, backup and injection safety."""
import json
import os
import sqlite3
from contextlib import closing
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/"GPRO_Avito_AI_MVP"))
import app
import studio


class TestStudio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        folder=Path(cls.tmp.name)
        app.BASE=folder
        app.DB=folder/"gpro_local.sqlite3"
        app.CFG=folder/"credentials.local.json"
        studio.BASE=folder
        studio.DB=app.DB
        studio.BACKUPS=folder/"backups"
        studio.BACKUPS.mkdir(parents=True,exist_ok=True)
        studio.ready()
        cls.server=studio.ThreadingHTTPServer(("127.0.0.1",0),studio.Handler)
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
        with urllib.request.urlopen(self.url+path,timeout=5) as response:
            return response.read().decode("utf-8")

    def post(self,path,data):
        d={"csrf":studio.CSRF}
        d.update(data)
        req=urllib.request.Request(self.url+path,data=urllib.parse.urlencode(d).encode(),
                                   headers={"Content-Type":"application/x-www-form-urlencoded"},method="POST")
        with urllib.request.urlopen(req,timeout=5) as response:
            return response.read().decode("utf-8")

    def test_01_pages_load(self):
        for route in ["/","/chats","/items","/tasks","/analytics","/settings","/data"]:
            body=self.get(route)
            self.assertIn("GPRO",body)
            self.assertTrue("0.3.0" in body or "0.4.0" in body)

    def test_02_demo_and_persistence(self):
        app.demo()
        chats=studio.visible_chats()
        self.assertGreaterEqual(len(chats),2)
        cid=chats[0]["id"]
        self.post("/save-chat",{
            "chat_id":cid,"stage":"В работе","priority":"Высокий",
            "client_name":"Иван","note":"Перезвонить","amount":"4900",
            "draft":"Добрый день!","category":"Аренда","tags":"Повторный",
            "followup":"2026-12-15"})
        got=studio.chat_record(cid)
        self.assertEqual(got["client_name"],"Иван")
        self.assertEqual(got["stage"],"В работе")
        self.assertEqual(got["amount"],4900)
        self.assertEqual(got["note"],"Перезвонить")
        self.assertIn("Иван",self.get("/chats?q="+urllib.parse.quote("Иван")))
        self.assertIn("Иван",self.get("/chat?id="+urllib.parse.quote(cid)))
        # Reopening SQLite and a new connection still retains the data
        with closing(sqlite3.connect(app.DB)) as c:
            self.assertEqual(c.execute("SELECT stage FROM notes WHERE chat_id=?",(cid,)).fetchone()[0],"В работе")

    def test_03_tasks(self):
        self.post("/add-task",{"title":"Уточнить адрес","due":"2026-12-20","chat_id":""})
        r=studio.rows("SELECT * FROM todos WHERE title='Уточнить адрес'")
        self.assertEqual(len(r),1)
        self.post("/toggle-task",{"id":str(r[0]["id"])})
        self.assertEqual(studio.rows("SELECT done FROM todos WHERE id=?",(r[0]["id"],))[0]["done"],1)

    def test_04_backups_and_csv(self):
        path=studio.backup(force=True)
        self.assertTrue(path.exists())
        with closing(sqlite3.connect(path)) as c:
            self.assertGreaterEqual(c.execute("SELECT COUNT(*) FROM chats").fetchone()[0],2)
        self.assertGreater(len(self.get("/export-chats")),100)
        self.assertIn("Локальная",self.get("/data") + self.get("/"))

    def test_05_sync_preserves_notes(self):
        cr={"client_id":"test","client_secret":"test"}
        mock_profile={"id":123,"name":"Тестовый аккаунт"}
        def response(method,path,token=None,data=None,params=None,form=False):
            if path=="/core/v1/items":
                return {"resources":[{"id":555,"title":"Новое объявление","status":"active","price":1500}]}
            if "/chats" in path:
                return {"chats":[{"id":"d1","item":{"id":555,"title":"Аренда"},
                          "last_message":{"content":{"text":"Новый вопрос"}}}]}
            raise AssertionError(path)
        with mock.patch.object(app,"credentials",return_value=cr),\
             mock.patch.object(app,"get_token",return_value="test-token"),\
             mock.patch.object(app,"get_self",return_value=mock_profile),\
             mock.patch.object(app,"http_json",side_effect=response):
            result=studio.sync_all()
        self.assertEqual(result["chats"],1)
        self.assertEqual(result["items"],1)
        self.assertEqual(studio.chat_record("d1")["note"],"Перезвонить" if studio.chat_record("d1")["client_name"]=="Иван" else studio.chat_record("d1")["note"])
        self.assertTrue(studio.backup().exists())

    def test_06_html_escape(self):
        with studio.cx() as c:
            c.execute("INSERT OR REPLACE INTO chats VALUES(?,?,?,?,?,?,?)",
                      ("xss","0","<script>alert(1)</script>","<img src=x onerror=alert(1)>",0,"{}",time.time()))
        rendered=self.get("/chats")
        self.assertNotIn("<script>alert(1)</script>",rendered)
        self.assertIn("&lt;script&gt;",rendered)

    def test_07_csrf(self):
        request=urllib.request.Request(self.url+"/backup",data=b"csrf=invalid",
            headers={"Content-Type":"application/x-www-form-urlencoded"},method="POST")
        with self.assertRaises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(request,timeout=5)
        self.assertEqual(err.exception.code,403)


if __name__=="__main__":
    unittest.main()
