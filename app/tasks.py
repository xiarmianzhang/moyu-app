"""并行任务管理。

一个会话一个 :class:`~app.engine.ChatSession`，互不影响；
同时最多跑 ``max_parallel`` 个（手机内存/网络有限，默认 3）。

UI 只通过这里发指令，事件仍然通过 ``emit`` 广播，
由 UI 根据 ``conv_id`` 决定是渲染还是只提示。
"""

from __future__ import annotations

from .engine import ChatSession

DEFAULT_MAX_PARALLEL = 3


class TaskManager:
    def __init__(self, store, settings, emit, on_update=None, max_parallel=None,
                 client_factory=None):
        self.store = store
        self.settings = settings
        self._emit = emit
        self.on_update = on_update
        self._max_parallel = max_parallel
        # 测试时可以塞一个假客户端进来，避免真的联网
        self.client_factory = client_factory
        self.sessions = {}

    # -- 配置 ------------------------------------------------------------
    @property
    def max_parallel(self):
        if self._max_parallel:
            return max(1, int(self._max_parallel))
        try:
            value = int(self.settings.get("max_parallel") or DEFAULT_MAX_PARALLEL)
        except (TypeError, ValueError):
            value = DEFAULT_MAX_PARALLEL
        return max(1, min(6, value))

    # -- 查询 ------------------------------------------------------------
    def is_busy(self, conv_id):
        session = self.sessions.get(conv_id)
        return bool(session and session.busy)

    def busy_ids(self):
        return {cid for cid, session in self.sessions.items() if session.busy}

    def busy_count(self):
        return len(self.busy_ids())

    def other_busy_count(self, conv_id):
        return len(self.busy_ids() - {conv_id})

    def session_for(self, conv_id):
        return self.sessions.get(conv_id)

    # -- 操作 ------------------------------------------------------------
    def _make(self, conv):
        cid = conv["id"]

        def _persist(_conv=conv):
            if self.on_update:
                self.on_update(_conv)

        client = self.client_factory(conv) if self.client_factory else None
        session = ChatSession(conv, self.settings, emit=self._emit,
                              on_update=_persist, client=client)
        self.sessions[cid] = session
        return session

    def send(self, conv, text):
        """返回 (成功?, 原因)。原因取值：busy / limit / empty。"""
        text = (text or "").strip()
        if not text:
            return False, "empty"
        cid = conv["id"]
        session = self.sessions.get(cid)
        if session is not None and session.busy:
            return False, "busy"
        if len(self.busy_ids() - {cid}) >= self.max_parallel:
            return False, "limit"
        session = session or self._make(conv)
        if not session.send(text):
            return False, "busy"
        return True, None

    def regenerate(self, conv):
        cid = conv["id"]
        session = self.sessions.get(cid)
        if session is not None and session.busy:
            return False, "busy"
        if len(self.busy_ids() - {cid}) >= self.max_parallel:
            return False, "limit"
        session = session or self._make(conv)
        if not session.regenerate():
            return False, "empty"
        return True, None

    def stop(self, conv_id):
        session = self.sessions.get(conv_id)
        if session is not None:
            session.stop()
            return True
        return False

    def stop_all(self):
        for session in self.sessions.values():
            session.stop()

    def forget(self, conv_id):
        """删除会话时调用：先停掉，再丢掉引用。"""
        self.stop(conv_id)
        self.sessions.pop(conv_id, None)
