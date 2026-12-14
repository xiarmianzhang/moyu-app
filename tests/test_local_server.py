"""用本地假服务端跑通真实的 HTTP/SSE 链路（不需要外网、不需要 Key）。

    cd moyu && python -m unittest tests.test_local_server -v
"""

from __future__ import annotations

import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.api import ApiError, ChatClient  # noqa: E402
from app.config import Settings  # noqa: E402

CHUNKS = [
    {"choices": [{"delta": {"reasoning_content": "先想结构。"}}]},
    {"choices": [{"delta": {"reasoning_content": "再写正文。"}}]},
    {"choices": [{"delta": {"content": "秋天"}}]},
    {"choices": [{"delta": {"content": "的风"}}]},
    {"choices": [{"delta": {"content": "很凉。"}, "finish_reason": "stop"}]},
    {"choices": [], "usage": {"prompt_tokens": 21, "completion_tokens": 13, "total_tokens": 34}},
]


class Handler(BaseHTTPRequestHandler):
    reject_param = None

    def log_message(self, *args):
        pass

    def _json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.endswith("/models"):
            self._json(200, {"data": [{"id": "fake-model"}]})
        else:
            self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if not self.headers.get("Authorization"):
            self._json(401, {"error": {"message": "missing key"}})
            return
        reject = Handler.reject_param
        if reject and reject in body:
            self._json(400, {"error": {"message": "Unrecognized request argument supplied: %s" % reject}})
            return
        if not body.get("stream"):
            self._json(200, {
                "choices": [{"message": {"content": "秋天的风很凉。", "reasoning_content": "先想结构。"},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 21, "completion_tokens": 13, "total_tokens": 34},
            })
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        for chunk in CHUNKS:
            self.wfile.write(("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode("utf-8"))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


class LocalServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Handler.reject_param = None
        self.dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".testtmp")
        os.makedirs(self.dir, exist_ok=True)
        self.settings = Settings(self.dir)
        self.settings.set("api_base", "http://127.0.0.1:%d/v1" % self.port)
        self.settings.set("api_key", "sk-test")
        self.settings.set("model", "fake-model")

    def test_stream_concat(self):
        client = ChatClient(self.settings)
        texts, reasoning, usage = [], [], None
        for event in client.stream([{"role": "user", "content": "你好"}]):
            if event["type"] == "content":
                texts.append(event["text"])
            elif event["type"] == "reasoning":
                reasoning.append(event["text"])
            elif event["type"] == "usage":
                usage = event["usage"]
        self.assertEqual("".join(texts), "秋天的风很凉。")
        self.assertEqual("".join(reasoning), "先想结构。再写正文。")
        self.assertEqual(usage["total_tokens"], 34)

    def test_auto_strip_unsupported_param(self):
        """服务端 400 报「不认识的参数」时，客户端应去掉该参数重试。"""
        Handler.reject_param = "stream_options"
        client = ChatClient(self.settings)
        texts = [
            event["text"]
            for event in client.stream([{"role": "user", "content": "你好"}])
            if event["type"] == "content"
        ]
        self.assertEqual("".join(texts), "秋天的风很凉。")
        self.assertIn("stream_options", self.settings.get("skip_params"))

    def test_bad_key_raises(self):
        self.settings.set("api_key", "")
        client = ChatClient(self.settings)
        with self.assertRaises(ApiError) as ctx:
            list(client.stream([{"role": "user", "content": "你好"}]))
        self.assertIn("401", str(ctx.exception))

    def test_probe(self):
        client = ChatClient(self.settings)
        ok, message = client.probe()
        self.assertTrue(ok)
        self.assertIn("1", message)

    def test_non_stream_complete(self):
        # 非流式请求走的是普通 JSON 响应
        client = ChatClient(self.settings)
        result = client.complete([{"role": "user", "content": "你好"}])
        self.assertEqual(result["content"], "秋天的风很凉。")
        self.assertEqual(result["reasoning"], "先想结构。")
        self.assertEqual(result["usage"]["total_tokens"], 34)


if __name__ == "__main__":
    unittest.main(verbosity=2)
