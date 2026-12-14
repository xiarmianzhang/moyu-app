"""并行任务管理（TaskManager）的测试。

    cd moyu && python -m unittest tests.test_tasks -v
"""

from __future__ import annotations

import os
import shutil
import sys
import threading
import time
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import Settings  # noqa: E402
from app.store import Store  # noqa: E402
from app.tasks import TaskManager  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEST_TMP = os.path.join(ROOT, ".testtmp")


def make_dir(prefix):
    os.makedirs(TEST_TMP, exist_ok=True)
    path = os.path.join(TEST_TMP, "%s-%s" % (prefix, uuid.uuid4().hex[:8]))
    os.makedirs(path, exist_ok=True)
    return path


class SlowClient:
    """每次吐一个字，可控速度，方便观察并行。"""

    def __init__(self, chunks=3, delay=0.08, fail=False):
        self.chunks = chunks
        self.delay = delay
        self.fail = fail
        self.started = threading.Event()

    def stream(self, messages, cancel=None):
        self.started.set()
        for _ in range(self.chunks):
            if cancel is not None and cancel.is_set():
                return
            yield {"type": "content", "text": "字"}
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("boom")
        yield {"type": "usage", "usage": {"prompt_tokens": 3, "completion_tokens": self.chunks,
                                          "total_tokens": 3 + self.chunks}}
        yield {"type": "finish", "reason": "stop"}


class TaskManagerCase(unittest.TestCase):
    def setUp(self):
        self.dir = make_dir("moyu-tasks")
        self.store = Store(self.dir).load()
        self.settings = Settings(self.dir)
        self.events = []
        self.updates = []
        self.clients = []

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _manager(self, max_parallel=3, **client_kwargs):
        def factory(_conv):
            client = SlowClient(**client_kwargs)
            self.clients.append(client)
            return client

        return TaskManager(
            self.store, self.settings,
            emit=lambda event: self.events.append(event),
            on_update=lambda conv: self.updates.append(conv["id"]),
            max_parallel=max_parallel,
            client_factory=factory,
        )

    def _wait(self, manager, timeout=5.0):
        deadline = time.time() + timeout
        while manager.busy_count() and time.time() < deadline:
            time.sleep(0.01)

    # -- 用例 ------------------------------------------------------------
    def test_two_conversations_run_in_parallel(self):
        manager = self._manager()
        a = self.store.create("A")
        b = self.store.create("B")
        ok_a, _ = manager.send(a, "写 A")
        ok_b, _ = manager.send(b, "写 B")
        self.assertTrue(ok_a and ok_b)
        self.assertEqual(manager.busy_count(), 2)
        self.assertTrue(manager.is_busy(a["id"]))
        self.assertTrue(manager.is_busy(b["id"]))
        self._wait(manager)
        self.assertEqual(manager.busy_count(), 0)
        self.assertEqual(a["messages"][-1]["content"], "字字字")
        self.assertEqual(b["messages"][-1]["content"], "字字字")
        self.assertEqual(a["messages"][0]["content"], "写 A")
        self.assertEqual(b["messages"][0]["content"], "写 B")

    def test_limit_is_enforced(self):
        manager = self._manager(max_parallel=1)
        a = self.store.create("A")
        b = self.store.create("B")
        ok, _ = manager.send(a, "写 A")
        self.assertTrue(ok)
        ok2, reason = manager.send(b, "写 B")
        self.assertFalse(ok2)
        self.assertEqual(reason, "limit")
        self.assertEqual(len(b["messages"]), 0)
        self._wait(manager)

    def test_same_conversation_cannot_double_send(self):
        manager = self._manager()
        a = self.store.create("A")
        manager.send(a, "第一次")
        ok, reason = manager.send(a, "第二次")
        self.assertFalse(ok)
        self.assertEqual(reason, "busy")
        self._wait(manager)
        self.assertEqual(sum(1 for m in a["messages"] if m["role"] == "user"), 1)

    def test_stop_one_keeps_other_running(self):
        manager = self._manager(chunks=12, delay=0.03)
        a = self.store.create("A")
        b = self.store.create("B")
        manager.send(a, "写 A")
        manager.send(b, "写 B")
        time.sleep(0.1)
        manager.stop(a["id"])
        self._wait(manager)
        self.assertEqual(manager.busy_count(), 0)
        # A 被截断，B 完整
        a_text = a["messages"][-1]["content"]
        b_text = b["messages"][-1]["content"]
        self.assertLess(len(a_text), len(b_text))
        self.assertEqual(b_text, "字" * 12)

    def test_events_carry_conv_id(self):
        manager = self._manager()
        a = self.store.create("A")
        b = self.store.create("B")
        manager.send(a, "写 A")
        manager.send(b, "写 B")
        self._wait(manager)
        ids = {event.get("conv_id") for event in self.events}
        self.assertIn(a["id"], ids)
        self.assertIn(b["id"], ids)
        # 每个会话都有 user_added / assistant_added / finished
        for cid in (a["id"], b["id"]):
            kinds = [e["type"] for e in self.events if e.get("conv_id") == cid]
            self.assertIn("user_added", kinds)
            self.assertIn("assistant_added", kinds)
            self.assertIn("finished", kinds)

    def test_on_update_gets_the_right_conversation(self):
        """后台会话落盘时要带上自己的 conv，否则时间戳会记到当前会话上。"""
        manager = self._manager()
        a = self.store.create("A")
        b = self.store.create("B")
        manager.send(a, "写 A")
        manager.send(b, "写 B")
        self._wait(manager)
        self.assertIn(a["id"], self.updates)
        self.assertIn(b["id"], self.updates)

    def test_forget_stops_and_drops(self):
        manager = self._manager(chunks=20, delay=0.03)
        a = self.store.create("A")
        manager.send(a, "写 A")
        time.sleep(0.05)
        manager.forget(a["id"])
        self.assertIsNone(manager.session_for(a["id"]))
        self.assertFalse(manager.is_busy(a["id"]))
        self._wait(manager)

    def test_regenerate_runs_again(self):
        manager = self._manager()
        a = self.store.create("A")
        manager.send(a, "写 A")
        self._wait(manager)
        self.assertEqual(len(a["messages"]), 2)
        ok, reason = manager.regenerate(a)
        self.assertTrue(ok, reason)
        self._wait(manager)
        self.assertEqual(len(a["messages"]), 2)
        self.assertEqual(a["messages"][0]["content"], "写 A")

    def test_error_is_reported_and_capacity_freed(self):
        manager = self._manager(fail=True)
        a = self.store.create("A")
        manager.send(a, "写 A")
        self._wait(manager)
        self.assertEqual(manager.busy_count(), 0)
        self.assertTrue(a["messages"][-1].get("error"))


class RenameCase(unittest.TestCase):
    def test_rename_persists(self):
        path = make_dir("moyu-rename")
        try:
            store = Store(path).load()
            conv = store.create("原标题")
            self.assertTrue(store.rename(conv["id"], "  新标题  "))
            again = Store(path).load()
            self.assertEqual(again.get(conv["id"])["title"], "新标题")
        finally:
            shutil.rmtree(path, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
