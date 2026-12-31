"""本机只读任务树。所有业务动作仍由现有 CLI 负责。"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
from pathlib import Path
import secrets
import sqlite3
import threading
import time
import webbrowser

from mesh_graph import read_dashboard

HTML_FILE = Path(__file__).resolve().parent / "task_console" / "index.html"


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def page(token=""):
    return HTML_FILE.read_bytes().replace(b"__QB_VIEW_TOKEN__", token.encode("ascii"), 1)


class View:
    """每个服务共用一份只读投影缓存，不复用历史任务或其他客户端的会话。"""

    def __init__(self, db_path, demo=False, mission=None):
        self.path = Path(db_path)
        self.demo = demo
        self.mission = mission
        self.key = secrets.token_urlsafe(32)
        self.html = page(self.key)
        self.lock = threading.Lock()
        self.latest = None
        self.signature = None
        self.last_check = 0.0
        self.last_seen = time.monotonic()

    def wait_for_change(self, previous):
        """有可见观察者才短时等待，变化即答。不持有长事务，不修改内核的写入路径。"""
        deadline = time.monotonic() + 2.0
        while True:
            raw, tag = self.payload(watching=True)
            remaining = deadline - time.monotonic()
            if previous != tag or self.demo or remaining <= 0:
                return raw, tag
            # 文件时间戳与 WAL 长度先行过滤；休眠期间不占用缓存锁。
            time.sleep(min(0.16, remaining))

    def payload(self, *, watching=False):
        with self.lock:
            current = time.monotonic()
            self.last_seen = current
            sig = []
            if not self.demo:
                for f in (self.path, Path(str(self.path) + "-wal")):
                    try:
                        s = f.stat()
                        sig.append((s.st_ino, s.st_mtime_ns, s.st_size))
                    except FileNotFoundError:
                        sig.append(None)
            # 多个页面共享一份投影；即使系统没有刷新文件时间也定期重新核对。
            if self.latest and self.signature == sig and (self.demo or current - self.last_check < (0.48 if watching else 2)):
                return self.latest
            raw = encode(read_dashboard(self.path, self.mission, self.demo))
            etag = '"' + hashlib.sha256(raw).hexdigest() + '"'
            self.latest = (raw, etag)
            self.signature = sig
            self.last_check = current
            return self.latest


class Dashboard(ThreadingHTTPServer):
    """只在本机回环地址按需启动；不托管任意路径。"""

    daemon_threads = True
    request_queue_size = 16
    allow_reuse_address = False

    def __init__(self, db_path, port=0, demo=False, mission=None):
        self.view = View(db_path, demo, mission)
        super().__init__(("127.0.0.1", port), Handler)
        self.authority = f"127.0.0.1:{self.server_port}"
        self.url = "http://" + self.authority


class Handler(BaseHTTPRequestHandler):
    server_version = "QuadBody"
    sys_version = ""

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body=b"", mime="text/plain; charset=utf-8", etag=None):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "connect-src 'self'; img-src data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        if etag:
            self.send_header("ETag", etag)
        if code != 304:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body and self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_GET(self):
        self._tree(self.server.view, self.path.partition("?")[0])

    def _tree(self, view, route, *, example=False):
        # 旧监工台也走同一校验；即使旧入口另行配置为局域网可见，也不外发进度树。
        authority = f"127.0.0.1:{self.server.server_port}"
        if self.client_address[0] != "127.0.0.1" or self.headers.get_all("Host") != [authority]:
            return self._send(403)
        if self.headers.get("Origin") not in (None, "http://" + authority):
            return self._send(403)
        if self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            return self._send(403)
        if route in ("/", "/index.html", "/tree"):
            view.last_seen = time.monotonic()
            return self._send(200, page() if example else view.html, "text/html; charset=utf-8")
        if route == "/api/tree":
            token = self.headers.get("X-QuadBody-View", "")
            if not token.isascii() or not secrets.compare_digest(token, view.key):
                return self._send(403)
            previous = self.headers.get("If-None-Match")
            watch = self.command == "GET" and self.headers.get("X-QuadBody-Watch") == "1" and previous
            try:
                raw, tag = view.wait_for_change(previous) if watch else view.payload()
            except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
                return self._send(
                    503, encode({"error": "任务库暂时不可读或没有指定的任务"}), "application/json"
                )
            if previous == tag:
                return self._send(304, etag=tag)
            return self._send(200, raw, "application/json; charset=utf-8", tag)
        return self._send(404)

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        self.close_connection = True
        self._send(405)

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_POST


def serve(db_path, port=0, demo=False, mission=None, open_page=False, idle_minutes=0):
    if not (0 <= port <= 65535) or idle_minutes < 0:
        raise ValueError("端口范围为 0–65535，空闲时间不得为负数")
    with Dashboard(db_path, port, demo, mission) as web:
        print("QuadBody Mesh | " + web.url + "/", flush=True)
        print("本机只读任务树，按 Ctrl+C 退出。关闭界面不改变任务。", flush=True)
        if open_page:
            webbrowser.open(web.url + "/", new=2)
        web.timeout = 1
        try:
            while not idle_minutes or time.monotonic() - web.view.last_seen < idle_minutes * 60:
                web.handle_request()
        except KeyboardInterrupt:
            pass
    return 0, {"ok": True, "state": "console_closed"}
