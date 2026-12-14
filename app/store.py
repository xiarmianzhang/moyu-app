"""会话存储：一个 JSON 文件装所有会话（手机上足够快，也方便整体备份）。"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid


def _now():
    return time.time()


def new_message(role, content="", reasoning=""):
    return {
        "id": uuid.uuid4().hex,
        "role": role,
        "content": content,
        "reasoning": reasoning,
        "ts": _now(),
        "usage": None,
        "error": None,
        "model": "",
        "duration": 0.0,
    }


def new_conversation(title="新对话", model="", thinking=False, effort="medium"):
    now = _now()
    return {
        "id": uuid.uuid4().hex,
        "title": title or "新对话",
        "created": now,
        "updated": now,
        "messages": [],
        "model": model,
        "thinking": thinking,
        "effort": effort,
    }


def _auto_title(text, limit=24):
    text = " ".join((text or "").split())
    if not text:
        return "新对话"
    if len(text) > limit:
        return text[:limit] + "…"
    return text


class Store:
    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.path = os.path.join(data_dir, "conversations.json")
        self.conversations = []
        self.current_id = None
        self._lock = threading.RLock()

    # -- 持久化 ----------------------------------------------------------
    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError):
            raw = {}
        items = raw.get("conversations") if isinstance(raw, dict) else None
        self.conversations = [c for c in (items or []) if isinstance(c, dict) and c.get("id")]
        for conv in self.conversations:
            conv.setdefault("messages", [])
            conv.setdefault("title", "新对话")
            conv.setdefault("created", _now())
            conv.setdefault("updated", conv["created"])
        current = raw.get("current_id") if isinstance(raw, dict) else None
        ids = [c["id"] for c in self.conversations]
        self.current_id = current if current in ids else (ids[0] if ids else None)
        return self

    def save(self):
        # 并行任务时多个线程都会落盘：加锁 + 每个线程用自己的临时文件，避免写坏
        with self._lock:
            payload = {"version": 1, "current_id": self.current_id, "conversations": self.conversations}
            try:
                os.makedirs(self.data_dir, exist_ok=True)
                tmp = "%s.%d.tmp" % (self.path, threading.get_ident())
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, ensure_ascii=False, indent=1)
                os.replace(tmp, self.path)
                return True
            except (OSError, RuntimeError, ValueError):
                return False

    # -- 会话操作 --------------------------------------------------------
    @property
    def conversations_sorted(self):
        return sorted(self.conversations, key=lambda c: c.get("updated", 0), reverse=True)

    @property
    def current(self):
        if self.current_id:
            for conv in self.conversations:
                if conv["id"] == self.current_id:
                    return conv
        return None

    def create(self, title="新对话", model="", thinking=False, effort="medium"):
        conv = new_conversation(title, model, thinking, effort)
        self.conversations.append(conv)
        self.current_id = conv["id"]
        self.save()
        return conv

    def get(self, cid):
        for conv in self.conversations:
            if conv["id"] == cid:
                return conv
        return None

    def select(self, cid):
        if self.get(cid):
            self.current_id = cid
            self.save()
            return True
        return False

    def delete(self, cid):
        conv = self.get(cid)
        if not conv:
            return False
        self.conversations.remove(conv)
        if self.current_id == cid:
            remaining = self.conversations_sorted
            self.current_id = remaining[0]["id"] if remaining else None
        self.save()
        return True

    def rename(self, cid, title):
        conv = self.get(cid)
        if not conv:
            return False
        conv["title"] = (title or "").strip() or "新对话"
        self.save()
        return True

    def touch(self, conv, auto_title_from=None):
        conv["updated"] = _now()
        if auto_title_from and conv.get("title") in ("", "新对话"):
            conv["title"] = _auto_title(auto_title_from)

    def backup(self):
        """导出前顺手备份一份，防止手机上的数据被误删。"""
        if not os.path.exists(self.path):
            return None
        target = os.path.join(self.data_dir, "conversations.backup.json")
        try:
            shutil.copyfile(self.path, target)
            return target
        except OSError:
            return None
