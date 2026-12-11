"""New-folder validation and the picker's hidden-folder filter."""

from __future__ import annotations

import shutil
import unittest
from pathlib import Path

import httpx

from app.fs_browse import folder_name_error, is_hidden_service_dir
from app.server import create_app

ROOT = Path(__file__).resolve().parent.parent


class FolderNameTests(unittest.TestCase):
    def test_rejects_invalid_windows_names(self) -> None:
        self.assertIsNone(folder_name_error("frontend"))
        self.assertIsNotNone(folder_name_error(""))
        self.assertIsNotNone(folder_name_error("   "))
        self.assertIsNotNone(folder_name_error("bad:name"))
        self.assertIsNotNone(folder_name_error("foo/bar"))
        self.assertIsNotNone(folder_name_error(".."))
        self.assertIsNotNone(folder_name_error("..\\outside"))
        self.assertIsNotNone(folder_name_error("CON"))
        self.assertIsNotNone(folder_name_error("nul.txt"))
        self.assertIsNotNone(folder_name_error("ends."))
        self.assertTrue(is_hidden_service_dir(".git"))
        self.assertTrue(is_hidden_service_dir("__pycache__"))
        self.assertTrue(is_hidden_service_dir("node_modules"))
        self.assertTrue(is_hidden_service_dir(".venv"))
        self.assertFalse(is_hidden_service_dir("src"))


class FolderApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = ROOT / "data" / f"_test_fs_{id(self):x}"
        if self.tmp.exists():
            shutil.rmtree(self.tmp)
        self.browse = self.tmp / "browse"
        for name in ("src", ".git", "__pycache__", "node_modules", ".venv", ".hidden"):
            (self.browse / name).mkdir(parents=True)
        self.app = create_app(db_path=self.tmp / "board.db")
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        self.lan = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("192.168.1.44", 4410)),
            base_url="http://testserver",
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await self.lan.aclose()
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_hidden_dirs_are_filtered_until_asked(self) -> None:
        plain = (await self.client.get("/api/fs/dirs", params={"path": str(self.browse)})).json()
        names = {item["name"] for item in plain["dirs"]}
        self.assertIn("src", names)
        self.assertNotIn(".git", names)
        self.assertNotIn("__pycache__", names)
        self.assertNotIn("node_modules", names)
        self.assertNotIn(".venv", names)
        self.assertGreaterEqual(plain["hidden_omitted"], 4)

        shown = (
            await self.client.get("/api/fs/dirs", params={"path": str(self.browse), "show_hidden": "true"})
        ).json()
        shown_names = {item["name"] for item in shown["dirs"]}
        self.assertIn(".git", shown_names)
        self.assertIn("node_modules", shown_names)

    async def test_create_folder_rejects_traversal_and_bad_names(self) -> None:
        self.assertEqual((await self.lan.post("/api/fs/mkdir", json={"parent": str(self.browse), "name": "x"})).status_code, 401)

        created = await self.client.post("/api/fs/mkdir", json={"parent": str(self.browse), "name": "fresh"})
        self.assertEqual(created.status_code, 200)
        self.assertTrue((self.browse / "fresh").is_dir())
        self.assertEqual(Path(created.json()["path"]).resolve().parent, self.browse.resolve())

        for bad in ("..", "../outside", "..\\outside", "CON", "bad:name", "fresh", "ends."):
            refused = await self.client.post("/api/fs/mkdir", json={"parent": str(self.browse), "name": bad})
            self.assertEqual(refused.status_code, 400, bad)
        self.assertFalse((self.tmp / "outside").exists())

        outside = self.tmp / "sibling"
        outside.mkdir()
        escaped = await self.client.post(
            "/api/fs/mkdir",
            json={"parent": str(self.browse), "name": "../sibling/nested"},
        )
        self.assertEqual(escaped.status_code, 400)
        self.assertFalse((outside / "nested").exists())


if __name__ == "__main__":
    unittest.main()
