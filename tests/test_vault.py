"""Windows-only tests for safe migration of Avito API credentials."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import vault


@unittest.skipUnless(os.name=="nt","Windows DPAPI only")
class VaultTests(unittest.TestCase):
    def make_app(self,folder):
        class Fake:
            CFG=Path(folder)/"credentials.local.json"
            def credentials(self):
                if not self.CFG.exists():
                    return None
                return json.loads(self.CFG.read_text(encoding="utf-8"))
        return Fake()

    def test_encrypt_save_load(self):
        with tempfile.TemporaryDirectory() as folder:
            fake=self.make_app(folder)
            self.assertTrue(vault.install(fake))
            vault.store(fake,{"client_id":"test-id","client_secret":"supersecret"})
            binary=vault.filename(fake).read_bytes()
            self.assertNotIn(b"supersecret",binary)
            self.assertFalse(fake.CFG.exists())
            self.assertEqual(fake.credentials()["client_secret"],"supersecret")

    def test_migrate_legacy(self):
        with tempfile.TemporaryDirectory() as folder:
            fake=self.make_app(folder)
            fake.CFG.write_text(json.dumps({"client_id":"old-id",
                                             "client_secret":"legacy-secret"}),encoding="utf-8")
            self.assertTrue(vault.install(fake))
            self.assertEqual(fake.credentials()["client_id"],"old-id")
            self.assertTrue(vault.filename(fake).exists())
            self.assertFalse(fake.CFG.exists())
            self.assertEqual(fake.credentials()["client_secret"],"legacy-secret")

    def test_encrypt_is_user_bound(self):
        with tempfile.TemporaryDirectory() as folder:
            fake=self.make_app(folder)
            vault.install(fake)
            vault.store(fake,{"client_id":"id","client_secret":"secret"})
            encrypted=vault.filename(fake).read_bytes()
            self.assertNotIn(b"secret",encrypted)
            self.assertIsNotNone(fake.credentials())


if __name__=="__main__":
    unittest.main()
