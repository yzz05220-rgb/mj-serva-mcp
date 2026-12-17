"""Offline tests. No browser or account needed."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


@unittest.skipUnless(sys.platform == "win32", "Windows lock")
class WindowsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        import server
        cfg = server.Config("11111111-2222-4333-8444-555555555555", "Demo", "owner",
                            "Chrome", None, self.root, self.root, self.root)
        self.enterContext(patch.object(server, "get_config", return_value=cfg))
        self.enterContext(patch.dict(os.environ, MJ_CONFIG_FILE=str(self.root / "config.json")))
        import windows_server as win
        self.win = win
        self.enterContext(patch.object(win, "cfg", cfg))
        self.browser = self.enterContext(patch.object(win, "browser"))

    def pending(self):
        self.path = self.root / "abc.json"
        self.path.write_text(json.dumps(dict(request="abc", status="pending",
                                             previous=["old"], prefix="ceramic cup")))

    def test_block_fast_and_unknown_download(self):
        with self.assertRaises(ValueError):
            self.win.imagine("A ceramic cup --fast", "abc", submit=True)
        with self.assertRaises(ValueError):
            self.win.download("11111111-2222-4333-8444-555555555555")
        self.browser.assert_not_called()

    def test_pending_blocks_second_submission(self):
        self.pending()
        with self.assertRaises(ValueError):
            self.win.imagine("A ceramic cup", "second", submit=True)
        self.browser.assert_not_called()

    def test_ignore_old_and_partial(self):
        self.pending()
        card = dict(prefix="ceramic cup", images=[0,1,2,3])
        self.browser.return_value = dict(jobs={"old":card, "new":dict(card, images=[0])})
        self.assertEqual(self.win.poll("abc")["status"], "pending")
        self.browser.return_value["jobs"]["new"] = card
        self.assertEqual(self.win.poll("abc")["job"], "new")

    def test_ambiguous_job(self):
        self.pending()
        card = dict(prefix="ceramic cup", images=[0,1,2,3])
        self.browser.return_value = dict(jobs={"first":card, "second":card})
        with self.assertRaises(ValueError):
            self.win.poll("abc")
        self.assertEqual(json.loads(self.path.read_text())["status"], "pending")
