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

    def test_do_not_resubmit_a_completed_edit(self):
        self.browser.return_value = dict(submitted=False)
        args = dict(text="Change the teapot glaze to green", request_id="tea", aspect="4:5",
                    sources=["11111111-2222-4333-8444-555555555555#1"], chinese="只改壶色")
        self.win.edit(**args)
        record = self.browser.call_args.kwargs["record"]
        record.update(status="complete", job="22222222-2222-4333-8444-555555555555")
        (self.root / "tea.json").write_text(json.dumps(record))
        self.assertTrue(self.win.edit(**args, submit=True)["duplicate"])
        with self.assertRaises(ValueError):
            self.win.edit(**dict(args, stylize=50), submit=True)
        self.assertEqual(self.browser.call_count, 1)

    def test_actual_parameters_and_display_percent(self):
        self.browser.return_value = dict(submitted=False)
        self.win.imagine("A ceramic teapot", "qa", stylize=230, chinese="陶瓷茶壶")
        record = self.browser.call_args.kwargs["record"]
        record.update(job="123", actual=["--raw", "--stylize 100", "--profile other"],
                      checked={"observed": {"stylize_percent": "57%", "selected": ["Relax"]}})
        result = self.win.save_recipe(record)
        self.assertIn("57%", result["summary"])
        self.assertIn("Stylize mismatch", result["discrepancies"])
        self.assertIn("Unexpected profile or moodboard code", result["discrepancies"])
        saved = json.loads(Path(result["parameters"]).read_text(encoding="utf8"))
        self.assertEqual(saved["chinese"], "陶瓷茶壶")
        self.assertEqual(saved["result_codes"], ["other"])
        self.assertEqual(saved["requested"]["stylize"], 230)

    def test_ambiguous_job(self):
        self.pending()
        card = dict(prefix="ceramic cup", images=[0,1,2,3])
        self.browser.return_value = dict(jobs={"first":card, "second":card})
        with self.assertRaises(ValueError):
            self.win.poll("abc")
        self.assertEqual(json.loads(self.path.read_text())["status"], "pending")
