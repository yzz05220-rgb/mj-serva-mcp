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
        self.enterContext(patch.object(win, "settings", {"windows_personal": {"name":"Pinned","code":"user01"}}))
        self.enterContext(patch.object(win, "cfg", cfg))
        self.enterContext(patch.object(win, "queue", self.root / "queue"))
        self.wake = self.enterContext(patch.object(win, "wake"))
        self.browser = self.enterContext(patch.object(win, "browser"))

    def pending(self):
        self.path = self.root / "abc.json"
        self.path.write_text(json.dumps(dict(request="abc", status="pending",
                                             previous=["old"], prefix="ceramic cup")))

    def test_idle_cleanup_waits_and_does_not_interrupt_pending(self):
        marker = self.root / "last-use"
        marker.touch()
        self.assertTrue(self.win.dispatch_step())
        self.browser.assert_not_called()
        os.utime(marker, (0,0))
        self.assertFalse(self.win.dispatch_step())
        self.browser.assert_called_once_with("finish")
        self.pending()
        marker.touch()
        os.utime(marker, (0,0))
        self.assertFalse(self.win.dispatch_step())
        self.browser.assert_called_once_with("finish")

    def test_profile_required_even_for_old_clients(self):
        self.browser.return_value = dict(submitted=False)
        for legacy in (False,True):
            result = self.win.imagine("A white jug", "jug", personal=legacy, moodboard="")
            self.assertEqual(result["plan"]["codes"], ["user01"])
        with patch.object(self.win, "settings", {}), self.assertRaises(ValueError):
            self.win.imagine("A white jug", "jug", personal=False)
        self.assertEqual(self.browser.call_count,2)

    def test_default_pair_and_one_edit(self):
        w = self.win
        w.settings.update(windows_board={"name":"Board 1","code":"board01"},windows_speed="Web")
        params = dict(text="A blue ceramic cup on linen",request_id="pair",chinese="杯子",stylize=90,submit=True)
        response = w.imagine(**params)
        self.assertEqual([r["request"] for r in response["items"]], ["pair","pair-plain"])
        self.assertEqual([r["board"] for r in response["items"]], ["Board 1",""])
        self.assertEqual([r["speed"] for r in response["items"]], ["Web","Web"])
        self.assertTrue(all(r.get("duplicate") for r in w.imagine(**params)["items"]))
        self.assertEqual(len(list(w.queue.glob("*.json"))),2)
        self.browser.assert_not_called()
        rows = w.batch([w.BatchItem(text=params["text"],request_id=f"img{i}",chinese="杯子")
                        for i in range(16)])["items"]
        self.assertEqual(len(rows),32)
        self.assertTrue(all(r["profile"]=="Pinned" and r["status"]=="validated" for r in rows))
        self.assertEqual(sum(bool(r["board"]) for r in rows),16)
        self.browser.side_effect = RuntimeError("Fast time unavailable. Queue paused.")
        with self.assertRaisesRegex(RuntimeError, "Fast time unavailable"):
            w.dispatch_step()
        self.assertEqual(len(list(w.queue.glob("*.json"))),2)
        self.assertFalse((self.root / "pair.json").exists())
        self.assertEqual(len(w.variants(w.BatchItem(text=params["text"],request_id="edit",chinese="杯子",
                        sources=["11111111-2222-4333-8444-555555555555#1"]))),1)

    def test_block_fast_and_unknown_download(self):
        with self.assertRaises(ValueError):
            self.win.imagine("A ceramic cup --fast", "abc", submit=True, moodboard="")
        result = self.win.imagine("A ceramic cup --fast", "paired", submit=True, chinese="陶瓷杯")
        self.assertEqual(result["items"][0]["status"], "invalid")
        with self.assertRaises(ValueError):
            self.win.download("11111111-2222-4333-8444-555555555555")
        self.browser.assert_not_called()

    def test_pending_does_not_block_distinct_submission(self):
        self.pending()
        self.browser.return_value = dict(submitted=True)
        self.win.imagine("A ceramic cup", "second", moodboard="", chinese="瓷杯", submit=True)
        self.browser.assert_called_once()

    def test_sixteen_items_resume_rejection_and_same_prefix(self):
        w = self.win
        photo = self.root / "source.png"
        photo.write_bytes(b"mock photo")
        items = [w.BatchItem(request_id=f"job{i}", moodboard="", text="A long view of the wide meadow " * 4 + str(i),
                             sources=[str(photo)] if i % 2 else None, chinese="草地") for i in range(16)]
        self.assertEqual(len(w.batch(items)["items"]), 16)
        self.browser.assert_not_called()
        self.wake.assert_not_called()
        self.assertEqual(w.batch(items[1:2], submit=True)["items"][0]["status"], "invalid")
        with patch.object(w.time, "time_ns", return_value=100):
            for group in (items[:9], items[9:]):
                self.assertTrue(all(r["status"]=="queued" for r in w.batch(group, True, True)["items"]))
        self.assertTrue(all(r["duplicate"] for r in w.batch(items, True, True)["items"]))
        sent = []
        jobs = {}
        def simulate(mode, **kw):
            if mode == "status":
                return dict(jobs={k:dict(v,images=list(range(4))) for k,v in jobs.items()})
            rec = kw["record"]
            self.assertEqual(rec["plan"]["codes"], ["user01"])
            sent.append(rec["request"])
            if rec["request"] == "job4":
                raise RuntimeError("Failed preflight")
            rec.update(previous=list(jobs),checked={},priorRejections=0)
            w.write_record(Path(kw["ledger"]),rec)
            body = rec["plan"]["body"]
            if rec["request"] == "job2":
                return dict(submitted=True, snapshot=dict(jobs=jobs,rejected=[body]))
            jobs[rec["request"]] = dict(prefix=body,images=[])
            if rec["request"] == "job6":
                raise RuntimeError("Connection lost after click")
            return dict(submitted=True,snapshot=dict(jobs=jobs))
        self.browser.side_effect = simulate
        ids = [i.request_id for i in items]
        w.dispatch_step()
        self.assertEqual(w.batch_status(ids, resume=True)["items"][0]["status"],"pending")
        for _ in range(24):
            if not w.dispatch_step():
                break
        self.assertEqual(sent,ids)
        for row in w.batch_status(ids)["items"]:
            req = row["request"]
            self.assertEqual(row["status"],{"job2":"rejected","job4":"failed"}.get(req,"complete"))
            if "job" in row:
                self.assertEqual(row["job"],req)
        self.assertFalse(list(w.queue.glob("*.json")))

    def test_old_rejection_and_partial_job(self):
        self.pending()
        w = self.win
        rec = json.loads(self.path.read_text())
        rec.update(plan=dict(body="ceramic cup"),priorRejections=1)
        state = dict(jobs={},rejected=["ceramic cup","ceramic cup with sugar"])
        w.reconcile(rec,state)
        self.assertEqual(rec["status"],"pending")

        state["jobs"]["cup"] = dict(prefix="ceramic cup",images=[])
        w.reconcile(rec,state)
        self.assertEqual(rec["job"],"cup")
        state["rejected"].append("ceramic cup")
        w.reconcile(rec,state)
        self.assertEqual(rec["status"],"pending")

    def test_same_edit_on_sixteen_photos_waits_for_job_ids(self):
        w = self.win
        items = []
        for i in range(16):
            photo = self.root / f"{i}.png"
            photo.write_bytes(bytes([i]))
            items.append(w.BatchItem(request_id=f"edit{i}", text="Keep the pose and change the background",
                                     chinese="只换背景", sources=[str(photo)]))
        w.batch(items, submit=True, upload=True)
        jobs, sent = {}, []
        def simulate(mode, **kw):
            if mode == "status":
                return dict(jobs=jobs)
            rec = kw["record"]
            sent.append(rec["request"])
            rec.update(previous=list(jobs), checked={})
            w.write_record(Path(kw["ledger"]), rec)
            return dict(submitted=True)
        self.browser.side_effect = simulate
        for i in range(16):
            w.dispatch_step()
            w.dispatch_step()
            self.assertEqual(len(sent), i+1)
            jobs[f"card{i}"] = dict(prefix=items[i].text, images=list(range(4)))
        w.dispatch_step()
        self.assertFalse(w.dispatch_step())
        self.assertEqual([r["job"] for r in w.batch_status(sent)["items"]],list(jobs))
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
        self.win.imagine("A ceramic teapot", "qa", moodboard="", stylize=230, chinese="陶瓷茶壶")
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
