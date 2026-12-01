"""v0.4 tests: extension routes, database persistence and local advisor logic."""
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

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/"GPRO_Avito_AI_MVP"))
import app
import studio
import pro


class ProTests(unittest.TestCase):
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
        pro.ready()
        app.demo()
        cls.server=studio.ThreadingHTTPServer(("127.0.0.1",0),pro.Handler)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True)
        cls.thread.start()
        cls.addr=f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)
        cls.tmp.cleanup()

    def get(self,path):
        with urllib.request.urlopen(self.addr+path,timeout=10) as r:
            return r.read().decode("utf-8")

    def post(self,path,payload):
        values={"csrf":studio.CSRF}
        values.update(payload)
        data=urllib.parse.urlencode(values).encode()
        with urllib.request.urlopen(urllib.request.Request(
            self.addr+path,data=data,headers={"Content-Type":"application/x-www-form-urlencoded"},
            method="POST"),timeout=10) as r:
            return r.read().decode("utf-8")

    def test_01_pages(self):
        for path,heading in [
            ("/","Обзор"),("/pipeline","Доска сделок"),
            ("/assist","Локальный помощник"),("/health","Диагностика"),
            ("/analytics","Аналитика"),("/chats","Диалоги")
        ]:
            text=self.get(path)
            self.assertIn(heading,text)
            self.assertIn("0.4.0",text)

    def test_02_templates(self):
        n=studio.rows("SELECT count(*) n FROM templates")[0]["n"]
        self.assertGreater(n,3)
        self.post("/add-template",{"title":"Тестовый шаблон","category":"Аренда","body":"Добрый день!"})
        self.assertEqual(len(studio.rows("SELECT * FROM templates WHERE title=?",
                                          ("Тестовый шаблон",))),1)
        self.assertIn("Тестовый шаблон",self.get("/assist"))
        # data remains on disk across new database connections
        with closing(sqlite3.connect(app.DB)) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM templates WHERE title='Тестовый шаблон'").fetchone()[0],1)

    def test_03_suggestions_save_locally(self):
        studio.save_chat({"chat_id":"d1","client_name":"Иван","stage":"Новый","category":"Аренда"})
        self.post("/suggest",{"chat_id":"d1"})
        chat=studio.chat_record("d1")
        self.assertIn("Иван",chat["draft"])
        self.assertTrue(chat["draft"])
        self.assertEqual(chat["stage"],"Новый")

    def test_04_insights(self):
        chat=studio.chat_record("d1")
        suggestions=pro.local_insights(chat)
        self.assertTrue(suggestions)
        self.assertIn("Подсказки по обращению",self.get("/chat?id=d1"))
        self.assertIn("Доска сделок",self.get("/pipeline"))

    def test_05_backup_and_integrity(self):
        backup=studio.backup(force=True)
        self.assertTrue(backup.exists())
        self.assertIn("База данных исправна",self.get("/health"))

    def test_06_html_escape_templates(self):
        self.post("/add-template",{"title":"<script>alert(1)</script>",
                                    "category":"Универсальные","body":"<img src=x onerror=alert(1)>"})
        rendered=self.get("/assist")
        self.assertNotIn("<script>alert(1)</script>",rendered)
        self.assertIn("&lt;script&gt;",rendered)

    def test_07_csrf(self):
        request=urllib.request.Request(self.addr+"/add-template",data=b"csrf=invalid",
            headers={"Content-Type":"application/x-www-form-urlencoded"},method="POST")
        with self.assertRaises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(request,timeout=10)
        self.assertEqual(err.exception.code,403)


if __name__=="__main__":
    unittest.main()
