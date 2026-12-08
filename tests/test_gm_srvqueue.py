"""Game Monitor server queue and auto-stop: the state invariants, pure Python with the AWS / ssh calls mocked (under 2 s).
Run: py -3.12 -m unittest tests/test_gm_srvqueue.py   (the oracle for gm_srvqueue.check, asked for 2026-12-07)"""
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parents[1] / "tools" / "GameMonitor" / "app"
sys.path.insert(0, str(APP))
os.environ.pop("GM_READONLY", None)
import gm_autostop as A  # noqa: E402
import gm_scale  # noqa: E402
import gm_srvbatchrun as B  # noqa: E402
import gm_srvhome as H  # noqa: E402
import gm_srvqueue as S  # noqa: E402
import gm_takeback as T  # noqa: E402


def item(gid, state, **kv):
    return dict({"gid": gid, "name": gid, "state": state, "line": "", "rid": "r" if state in S.ACTIVE else ""}, **kv)


def queue(on, *items):
    return {"machine": "srv", "on": on, "items": list(items), "line": ""}


def mods():
    m = {"gm_hostjobs": mock.MagicMock(), "gm_machines": mock.MagicMock()}
    m["gm_hostjobs"].setup_view.return_value = None
    m["gm_machines"].all_runs.return_value = []
    return m


def until(f):
    for _ in range(300):
        if f():
            return
        time.sleep(0.01)


class PausedQueueHolds(unittest.TestCase):
    def test_paused_queue_holds_and_autostop_waits(self):
        q = queue(False, item("a", "waiting"), item("b", "rawc"))
        with mock.patch.object(S, "load", return_value=q):
            self.assertTrue(S.holds("srv"))
        self.assertEqual(S.check("srv", q), [])
        with mock.patch.dict(sys.modules, mods()), mock.patch.object(A.gm_hosts, "get", return_value={"builtin": False, "stop_when_done": True}), \
                mock.patch.object(S, "load", return_value=q):
            self.assertEqual(A.due("srv"), (None, "its queue carries on there"))

    def test_check_repairs_and_never_raises(self):
        q = queue("yes", item("a", "waiting"), item("a", "onboard"), item("c", "weird"))
        self.assertEqual(len(S.check("srv", q)), 3)
        self.assertEqual([i["state"] for i in q["items"]], ["waiting", "failed", "failed"])
        self.assertIs(q["on"], False)
        self.assertTrue(S.check("srv", {"items": None}))  # a broken record is said, not raised


class AutostopRetry(unittest.TestCase):
    def due(self, st, phase="on"):
        puts = []
        with mock.patch.dict(sys.modules, mods()), mock.patch.object(A.gm_hosts, "get", return_value={"builtin": False, "stop_when_done": True}), \
                mock.patch.object(S, "holds", return_value=False), mock.patch.object(A, "_state", return_value=st), \
                mock.patch.object(A, "_put", side_effect=lambda n, s: puts.append(s)), \
                mock.patch("gm_srvretry.kept_on", return_value=(False, "")), mock.patch("gm_cloud.server", return_value={"instance": "i"}), \
                mock.patch("gm_cloud.state", return_value={"phase": phase}):
            return A.due("srv"), puts

    def test_backoff_then_resend_then_off_stops_retrying(self):
        now = time.time()
        (run, why), _ = self.due({"retry": True, "failed_at": now - 10, "tries": 1})
        self.assertIsNone(run)
        self.assertIn("sent again", why)
        (run, _), _ = self.due({"retry": True, "failed_at": now - 100, "tries": 3})  # the third wait is 300 s
        self.assertIsNone(run)
        (run, _), _ = self.due({"retry": True, "failed_at": now - 400, "tries": 3})
        self.assertTrue(run)
        (run, why), puts = self.due({"retry": True, "failed_at": now - 400, "tries": 3}, phase="off")
        self.assertEqual((run, why), (None, "it is off"))
        self.assertFalse(puts[0]["retry"])

    def test_stop_runs_in_one_thread_and_a_second_request_is_dropped(self):
        go, started, calls = threading.Event(), threading.Event(), []

        def slow(name, rid="", why=""):
            calls.append(why)
            started.set()
            go.wait(2)
            return "stopped"
        with mock.patch.object(A, "shut", side_effect=slow):
            self.assertTrue(A.shut_bg("srv", "", "x"))
            started.wait(2)
            self.assertFalse(A.shut_bg("srv", "", "y"))
            go.set()
            until(lambda: "srv" not in A._BG)
        self.assertEqual(calls, ["x"])
        with mock.patch.object(A, "shut", side_effect=ValueError("boom")), mock.patch.object(A, "failed") as f:
            self.assertTrue(A.shut_bg("srv"))
            until(lambda: "srv" not in A._BG)
            f.assert_called_once()


class HomeNeverPullsDuringBring(unittest.TestCase):
    def tick(self, state):
        it = item("g", state, left=time.time(), t1=1)
        with mock.patch("gm_cloud.dry", return_value=False), mock.patch.object(H.gm_hosts, "added", return_value=[{"name": "srv"}]), \
                mock.patch.object(S, "load", return_value=queue(True, it)), mock.patch.object(H, "state", return_value={}), \
                mock.patch.object(H, "_go") as go, mock.patch("gm_space.job", return_value=None):
            H.tick(now=time.time())
        return go

    def test_no_pull_or_bucket_fetch_while_bring(self):
        self.assertFalse(self.tick("bring").called)
        self.assertTrue(self.tick("failed").called)  # the control: the same game, not in bring, is pulled


class FailedBringStaysQueued(unittest.TestCase):
    """Crazy Taxi, 2026-12-07: three failed bring backs ended as done, the game was taken off, the empty queue stopped the server."""
    def test_left_results_hold_the_server_and_the_game(self):
        left = item("ct", "failed", left=time.time() - 7200, t1=1)
        q = queue(False, left)
        self.assertEqual(S.check("srv", queue(False, dict(left, state="done")))[0], "ct is done with its results left on the server")
        with mock.patch("gm_space.job", return_value={"ok": False, "running": False, "ended": time.time()}), mock.patch.object(S, "load", return_value=q), \
                mock.patch("gm_srvhome.safe", return_value=False), mock.patch.object(S.R, "hold_idle"):
            self.assertTrue(S.holds("srv"))  # only on the server: auto-stop waits ...
            self.assertTrue(S.R.kept_on("srv", q)[0])  # ... and the empty queue keeps it on, two hours later too
            with self.assertRaises(ValueError):
                S.remove("srv", "ct")
            with mock.patch.object(S, "save"), mock.patch("gm_srvpin.pin_now", return_value="k" * 10), mock.patch("gm_estimate.started", return_value=""):
                S.start("srv", True)
        self.assertEqual((left["state"], left["bring_tries"], left["bring_at"]), ("bring", 1, None))  # Start the queue brings it again
        with mock.patch("gm_space.job", return_value={"ok": True, "running": False, "ended": time.time()}):
            self.assertFalse(S.R.unbrought("srv", dict(left, state="failed")))  # brought since: it may be taken off


class BatchRunBackoff(unittest.TestCase):
    def setUp(self):
        self.store = {}
        self.p = [mock.patch.object(B, "load", side_effect=lambda n: self.store), mock.patch.object(B, "_put", side_effect=lambda n, **kv: self.store.update(kv))]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()

    def test_cap_failure_backs_off_and_grows(self):
        def bad():
            raise OSError("no AWS")
        t0 = time.time()
        B._bg("srv", "cap", bad)
        until(lambda: not B.RUNNING)
        self.assertEqual(self.store["cap_fails"], 1)
        self.assertGreaterEqual(self.store["cap_next"], t0 + B.BACKOFF[0])
        B._bg("srv", "cap", bad)
        until(lambda: not B.RUNNING)
        self.assertGreaterEqual(self.store["cap_next"], t0 + B.BACKOFF[1])
        B._ok("srv", "cap")
        self.assertEqual((self.store["cap_fails"], self.store["cap_next"]), (0, 0))

    def test_finish_always_clears_running(self):
        self.store["finish"] = {"running": True}
        with mock.patch.object(B, "_finish_steps", side_effect=RuntimeError("stop failed")), mock.patch.object(B, "_say"):
            with self.assertRaises(RuntimeError):
                B._finish("srv")
        self.assertIs(self.store["finish"]["running"], False)


class ScaleRoom(unittest.TestCase):
    def room(self, s, active=1, starting=0, pending=0, most=8):
        with mock.patch.object(gm_scale, "get", return_value=s):
            return gm_scale.room("srv", most, active, starting, pending)[0]

    def test_at_most_one_per_tick_and_unsettled_games_count(self):
        roomy = {"on": True, "free_mb": 10**6, "game_mb": 1024}
        self.assertEqual(self.room(roomy), 1)  # plenty of room: still one
        self.assertEqual(self.room(roomy, starting=1), 0)  # a start going holds the next
        self.assertEqual(self.room(dict(roomy, free_mb=2048), pending=2), 0)  # two unsettled games take the memory
        self.assertEqual(self.room(dict(roomy, free_mb=3072), pending=2), 1)
        self.assertEqual(self.room({"on": False, "cores": 512, "total_mb": 10**7}), 1)  # sizing off: still one
        self.assertEqual(self.room(None, active=1), 0)

    def test_queue_counts_starting_and_pending(self):
        S.WORKING[("srv", "w")] = "start"
        try:
            with mock.patch("gm_runs.active", return_value=None), mock.patch.object(gm_scale, "counted", return_value=False), \
                    mock.patch.object(gm_scale, "room", return_value=(0, "")) as room, mock.patch.object(S.gm_hosts, "at_once", return_value=4):
                S._room("srv", [item("a", "rawc")], [item("w", "waiting")], False)
            self.assertEqual(room.call_args[0][2:], (1, 1, 1))  # active, starting, pending
        finally:
            S.WORKING.pop(("srv", "w"), None)


class SpotTakeBack(unittest.TestCase):
    """Linux64, 2026-12-07: AWS took the Spot server back at 22:36 and 23:01; Crazy Taxi and three more were marked failed, two done."""
    def setUp(self):
        import tempfile
        self.tmp, self.now = tempfile.TemporaryDirectory(), time.time()
        self.cloud = {"spot": True, "aws_state": "stopped", "reason": "Service initiated (2026-12-07 23:01:30 GMT)", "looked": self.now - 20,
                      "reason_code": "Server.SpotInstanceShutdown", "spot_status": "capacity-not-available", "sessions": []}
        self.reach, self.logs = {"fails": 2, "first_fail": self.now - 60, "last_ok": self.now - 90}, []
        self.p = [mock.patch.object(T.gm_hosts, "CACHE", Path(self.tmp.name)), mock.patch("gm_cloud.server", return_value={"instance": "i"}),
                  mock.patch("gm_cloud.dry", return_value=False), mock.patch("gm_cloud.state", side_effect=lambda n: self.cloud),
                  mock.patch("gm_reach.get", side_effect=lambda n: self.reach), mock.patch("gm_spot.cached", return_value={}),
                  mock.patch("gm_qlog.machine", side_effect=lambda n, t: self.logs.append(t)), mock.patch("gm_qlog.note"),
                  mock.patch.object(T.gm_hosts, "added", return_value=[{"name": "srv", "aws_instance": "i"}, {"name": "Small", "aws_instance": "j"}])]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()
        self.tmp.cleanup()

    def test_takeback_waits_logs_once_and_return_is_logged(self):
        self.assertTrue(T.note("srv"))
        T.note("srv")
        self.assertEqual(len(self.logs), 1)  # one plain line per take-back, not one per tick
        self.assertIn("AWS took the server back", self.logs[0])
        line = T.line("srv")
        self.assertIn("Waiting for the server to come back", line)
        self.assertIn("has none now", line)  # capacity-not-available, said plainly
        self.cloud.update(aws_state="running", reason="", reason_code="", spot_status="fulfilled")
        self.reach.update(fails=0, last_ok=time.time() + 1)
        self.assertIsNone(T.note("srv"))
        self.assertIn("AWS started the server again", self.logs[-1])
        self.assertTrue(T.history("srv")["events"][-1]["back"])

    def test_his_own_stop_is_not_a_takeback(self):
        self.cloud.update(reason="User initiated (2026-12-07 23:01:30 GMT)", reason_code="Client.UserInitiatedShutdown",
                          spot_status="instance-stopped-by-user")
        self.assertIsNone(T.taken("srv"))
        self.cloud.update(reason="", reason_code="", spot_status="marked-for-stop", aws_state="stopping")
        self.assertTrue(T.taken("srv"))  # the Spot request's own word is enough

    def test_three_in_an_hour_is_the_one_next_action(self):
        T._save("srv", {"events": [{"at": self.now - 3000 + 900 * k, "how": "aws", "back": self.now - 2900 + 900 * k} for k in range(2)]})
        T.note("srv")
        line = T.line("srv")
        self.assertTrue(line.startswith("AWS keeps taking srv back (3 times"), line)
        self.assertIn("Next: press Pause the queue", line)
        self.assertIn("Small", line)  # the other server he has

    def test_press_that_could_not_reach_it_is_a_cut_not_a_pass(self):
        self.cloud.update(aws_state="running", reason="", reason_code="", spot_status="")  # AWS not read yet, two misses: the 22:37 race
        rec, ended = {"id": "r", "started": self.now - 30}, {"state": "finished", "rc": 1, "ended": self.now}
        with mock.patch("gm_runs._read", return_value={"tail": ["could not start on srv: ssh aws64 exit 255, no ONBOARD-CHECK line"]}):
            self.assertTrue(S.R.press_cut("srv", rec, ended))
        self.reach.update(fails=0)
        with mock.patch("gm_runs._read", return_value={"tail": ["translate: partial"]}):
            self.assertFalse(S.R.press_cut("srv", rec, dict(ended, rc=0)))

    def test_unread_disk_is_not_nothing_to_bring(self):
        sets = []

        def setf(n, gid, **kv):
            sets.append(kv)
        why = "ct's folder on srv is not in the last disk check."
        S.R.bring_refused("srv", item("ct", "rawc", why="Raw C stopped: x"), True, why, {"error": "srv could not be read: exit 255", "games": []}, setf)
        self.assertEqual((sets[-1]["state"], sets[-1]["bring_at"]), ("bring", None))
        self.assertIn("waiting for the server to come back", sets[-1]["line"])
        self.cloud.update(aws_state="running", reason="", reason_code="", spot_status="")
        self.reach.update(fails=0)
        S.R.bring_refused("srv", item("ct", "rawc"), False, why, {"games": []}, setf)
        self.assertEqual(sets[-1]["state"], "done")  # a disk that was read and has no folder of it: nothing to bring, as before

    def test_check_puts_back_what_a_takeback_ended(self):
        t1 = self.now - 30
        ct = item("ct", "failed", t1=t1, failed=True, line="Raw C stopped: It stopped because 2 passes in a row got no further and nothing in "
                  "them was stuck to set aside. Nothing to bring back: nothing of ct is on srv (its disk was read just now).")
        atv = item("atv", "done", t1=t1, line="Nothing to bring back: nothing of atv is on srv (its disk was read just now).")
        mvc = item("mvc", "failed", t1=self.now - 9000, failed=True, line="Onboard did not finish: It could not start on srv: [WinError 5] "
                   "Access is denied: 'data\\\\srv.cloud.json.tmp' -> 'data\\\\srv.cloud.json'")
        old = item("old", "failed", t1=self.now - 9000, failed=True, line="Raw C stopped: It stopped because 2 passes in a row got no further.")
        mine = item("you", "failed", t1=t1, stopped=True, line="Raw C stopped: It stopped because 2 passes in a row got no further.")
        q = queue(True, ct, atv, mvc, old, mine)
        self.assertEqual(len(S.check("srv", q)), 3)
        self.assertEqual((ct["state"], ct["again"], ct["failed"]), ("rawc", 2, False))  # Raw C again, from its saved progress
        self.assertEqual((atv["state"], atv["bring_at"], atv["failed"]), ("bring", None, False))  # its folder is brought home and cleared
        self.assertEqual((mvc["state"], mvc["again"]), ("onboard", 1))  # a file here held open: not the game's fault either
        self.assertEqual((old["state"], mine["state"]), ("failed", "failed"))  # a real stop, and his own: left as they are
        self.assertEqual(S.check("srv", q), [])  # once only

    def test_queue_starts_and_brings_nothing_while_taken(self):
        q = queue(True, item("a", "rawc", t0=1), item("b", "bring", bring_at=1), item("w", "waiting"))
        sets = []
        with mock.patch.object(S, "load", return_value=q), mock.patch.object(S, "save"), mock.patch("gm_reach.down", return_value=""), \
                mock.patch("gm_reach.recover"), mock.patch.object(S, "_step") as step, mock.patch.object(S, "_in_thread") as start, \
                mock.patch.object(S, "_set", side_effect=lambda n, gid, **kv: sets.append((gid, kv))):
            S._tick("srv")
        self.assertFalse(step.called or start.called)
        self.assertIn("waits for the server to come back", dict(sets)["a"]["line"])
        self.assertIn("Waiting for the server to come back", dict(sets)[""]["q_line"])
        self.assertNotIn("failed", [i["state"] for i in q["items"]])


if __name__ == "__main__":
    unittest.main()
