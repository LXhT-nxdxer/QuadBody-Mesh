"""固定回环地址上的浏览器会话、本机消息桥和只读任务树。"""
from __future__ import annotations

from contextlib import closing
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
import threading
import time
from urllib.parse import parse_qs, urlsplit

import mesh_web
from .engine import open_read, StudioError
from . import capabilities
from .runtime import ROOT, ROLES, LIBS, _ID, require
from .plugin.bridge import PRIVATE, SCHEMAS, valid

PACKAGE = ROOT / "studio"
LIMIT = 128 * 1024
BROWSER_ERROR = "请双击「打开操控台.cmd」在默认浏览器授权，然后回到本页刷新。"


def token():
    return secrets.token_urlsafe(32)


def same(a, b):
    return (isinstance(a, str) and a.isascii() and bool(b)
            and secrets.compare_digest(a, b))


def encoded(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf8")


def brief(state, base):
    """侧栏仅接收白名单字段，任务标题默认隐藏；路径、正文、回执及额度留在浏览器。"""
    out = {k: state[k] for k in ("library", "agents", "prefs", "prefVersion", "setup", "legacyCount")}
    out.update(defaultWorkspace="", tasks=[], quota=[], baseUrl=base)
    for t in state["tasks"]:
        row = {k: t[k] for k in ("id", "version", "mode", "controller", "state", "created", "updated", "canComplete")}
        row["pendingApprovalCount"] = len(t.get("pendingApprovals", []))
        fallback = "协作任务 · " + row["id"][-8:]
        title = t["title"] if state["prefs"].get("shareTitles") is True else fallback
        if PRIVATE.search(title) or re.search(r"[\r\n@]|[/\\]|(?:密码|密钥|口令|凭证)[:：=]|[A-Za-z0-9_-]{40,}", title):
            title = fallback
        row.update(title=title, goal="", criteria="", workspace="", allow=[],
                   members=[dict(m, role=ROLES.get(m["id"], "成员")) for m in t["members"]], items=[])
        for item in t["items"]:
            sub = {k: item[k] for k in ("id", "actor", "state", "round", "model", "effort",
                                       "mode", "tokens", "elapsed", "deps", "prior") if k in item}
            sub.update(title=ROLES.get(sub["actor"], "协作步骤"), result="", error="", files=[])
            row["items"].append(sub)
        out["tasks"].append(row)
    return out


def revision(runtime, lib):
    """只取最新版本，不在 SSE 连接期间持有读事务。"""
    db = runtime.paths[lib]
    seq = 0
    if db.is_file():
        with closing(open_read(db)) as connection:
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='events'").fetchone():
                seq = connection.execute("SELECT max(seq) FROM events").fetchone()[0] or 0
    return seq, runtime.version


def choose_folder():
    # 对话框及 Tk 实例始终在独立进程的主线程使用，避免关闭后残留后台窗口。
    import subprocess
    import sys
    code = ("from tkinter import Tk, filedialog; root=Tk(); root.withdraw(); "
            "root.attributes('-topmost', True); "
            "print(filedialog.askdirectory(parent=root, title='选择本机项目文件夹', mustexist=True)); root.destroy()")
    try:
        result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code],
                                capture_output=True, timeout=180, encoding="utf8",
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode == 0:
            return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    raise StudioError("NO_PICKER", "本机文件夹选择器未响应。请直接粘贴项目的完整路径。")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, runtime):
        self.runtime = runtime
        self.last_seen = time.monotonic()
        self.closed = threading.Event()
        self.lock = threading.RLock()
        self.picker = threading.Lock()
        self.launcher, self.bridge, self.browser, self.csrf = (token() for _ in range(4))
        self.tickets, self.drafts, self.views = {}, {}, {}
        self.changes = 0
        self.generation = secrets.token_hex(6)
        super().__init__(("127.0.0.1", 0), Handler)
        self.host = "127.0.0.1:" + str(self.server_port)
        self.origin = "http://" + self.host
        self.cookie = "qb_studio_" + str(self.server_port)

    def handle_error(self, request, client_address):
        # 用户数据、请求路径和服务密钥均不输出到终端。
        pass

    def server_close(self):
        self.closed.set()
        super().server_close()

    def _expire(self):
        now = time.monotonic()
        for cache in (self.tickets, self.drafts):
            for key in list(cache):
                if cache[key][0] < now:
                    del cache[key]

    def ticket(self):
        with self.lock:
            self._expire()
            if len(self.tickets) >= 16:
                del self.tickets[next(iter(self.tickets))]
            key = token()
            self.tickets[key] = (time.monotonic() + 90,)
            return key

    def authorize(self, key):
        with self.lock:
            self._expire()
            return isinstance(key, str) and self.tickets.pop(key, None) is not None

    def bridge_action(self, message):
        op = message.get("op")
        fields = {k: v for k, v in message.items() if k != "op"}
        require(op in ("snapshot", "state", "capabilities", "command", "preferences",
                       "quota", "picker", "draft", "link") and valid(fields, SCHEMAS[op]))
        lib = fields["library"]
        if op in ("snapshot", "state"):
            # 版本不变时不遍历历史任务、不传输整张快照。
            seq, pref = revision(self.runtime, lib)
            version = f"{self.generation}-{lib}-{seq}-{pref}-{self.changes}-{self.runtime.approval_version(lib)}"
            if fields.get("since") == version:
                return dict(library=lib, baseUrl=self.origin + "/", revision=version, unchanged=True)
            if op == "state":
                return dict(self.runtime.snapshot(lib), revision=version)
            return dict(brief(self.runtime.snapshot(lib), self.origin + "/"), revision=version)
        if op == "capabilities":
            return dict(library=lib, simulated=lib == "demo",
                        members=[capabilities.describe(name, getattr(self.runtime, "cfg", {}).get(lib)) for name in capabilities.MEMBERS])
        if op == "command":
            result = self.runtime.command(lib, fields["action"], fields["payload"],
                                          fields["requestId"], fields.get("expected"))
            if fields["action"] == "delete":
                self.changes += 1
            return result
        if op == "preferences":
            result = self.runtime.preferences(lib, fields["prefs"], fields["expected"])
            self.changes += 1
            return result
        if op == "quota":
            result = self.runtime.refresh_quota(lib)
            self.changes += 1
            return result
        if op == "picker":
            require(lib == "live" and self.picker.acquire(False), "BUSY", "请选择已经打开的文件夹窗口。")
            try:
                return dict(path=choose_folder())
            finally:
                self.picker.release()
        url = self.origin + "/?lib=" + lib
        if op == "draft":
            # 不解析工作区，不写任务库，不触发审批；令牌单次、限时、仅本进程。
            with self.lock:
                self._expire()
                require(len(self.drafts) < 48, "BUSY", "未领取的草稿太多，请稍后再试。")
                key = secrets.token_hex(16)
                self.drafts[key] = (time.monotonic() + 900, lib, fields["draft"])
                url += "&draft=" + key
        else:
            if "id" in fields:
                target = fields["id"]
                require(_ID.fullmatch(target) and any(row["id"] == target
                        for row in self.runtime.engines[lib].tasks()), "MISSION_NOT_FOUND", "任务已不存在。")
                url += "&task=" + target
            if fields.get("tree"):
                url += "&tree=1"
            if fields.get("auth"):
                url += "#key=" + self.ticket()
        return dict(url=url)

    def draft(self, lib, key):
        with self.lock:
            self._expire()
            entry = self.drafts.get(key) if isinstance(key, str) else None
            require(entry and entry[1] == lib, "DRAFT_EXPIRED", "草稿已领取或已过期，请从侧栏重新发送。")
            del self.drafts[key]
            return entry[2]

    def tree(self, lib, mid, embedded):
        require(not mid or _ID.fullmatch(mid), "BAD_REQUEST", "任务编号格式不对。")
        if mid:
            require(any(row["id"] == mid for row in self.runtime.engines[lib].tasks()),
                    "MISSION_NOT_FOUND", "任务已不存在。")
        with self.lock:
            group = (lib, mid)
            if group not in self.views:
                while len(self.views) >= 20:
                    old = min(self.views, key=lambda x: self.views[x].last_seen)
                    del self.views[old]
                self.views[group] = mesh_web.View(self.runtime.paths[lib], mission=mid or None)
            view = self.views[group]
            view.last_seen = time.monotonic()
            if embedded:
                return (PACKAGE / "tree.html").read_bytes().replace(b"__QB_VIEW_TOKEN__", view.key.encode(), 1)
            return view.html

    def view_for(self, key):
        with self.lock:
            return next((v for v in self.views.values() if same(key, v.key)), None)


class Handler(BaseHTTPRequestHandler):
    server: Server
    server_version = "QuadBody"
    sys_version = ""
    timeout = 12

    def log_message(self, *args):
        pass

    def _headers(self, status, mime, length=None, etag=None, session=False, frame=False):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "SAMEORIGIN" if frame else "DENY")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                         "img-src data:; connect-src 'self'; frame-src 'self'; base-uri 'none'; "
                         "object-src 'none'; form-action 'none'; frame-ancestors " + ("'self'" if frame else "'none'"))
        if session:
            s = self.server
            self.send_header("Set-Cookie", f"{s.cookie}={s.browser}; Path=/; HttpOnly; SameSite=Strict")
        if etag:
            self.send_header("ETag", etag)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def _send(self, status, raw=b"", mime="application/json; charset=utf-8", **opts):
        self._headers(status, mime, len(raw), **opts)
        if raw:
            self.wfile.write(raw)

    def _data(self, data, **opts):
        self._send(200, encoded(dict(ok=True, data=data)), **opts)

    def _authorized(self):
        from http.cookies import CookieError
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
            entry = cookie.get(self.server.cookie)
            return bool(entry) and same(entry.value, self.server.browser)
        except CookieError:
            return False

    def _parse(self):
        length = self.headers.get("Content-Length", "")
        require(self.headers.get_all("Content-Length") == [length] and re.fullmatch(r"\d{1,6}", length)
                and not self.headers.get("Transfer-Encoding") and 1 <= int(length) <= LIMIT,
                "BAD_REQUEST", "请求为空或超出大小限制。")
        require(self.headers.get_content_type() == "application/json")
        info = json.loads(self.rfile.read(int(length)).decode("utf8"))
        require(isinstance(info, dict))
        encoded(info)
        return info

    def _handle(self):
        s = self.server
        try:
            require(self.headers.get_all("Host") == [s.host] and self.client_address[0] == "127.0.0.1"
                    and self.path.startswith("/") and not self.path.startswith("//"), "FORBIDDEN", "来源不匹配。")
            url = urlsplit(self.path)
            origin = self.headers.get_all("Origin") or []
            if url.path in ("/bridge", "/launcher"):
                require(not origin and self.command == "POST" and not self.headers.get("Sec-Fetch-Site")
                        and not url.query, "FORBIDDEN", "本机通道拒绝了请求。")
                if url.path == "/bridge":
                    require(same(self.headers.get("X-QuadBody-Bridge"), s.bridge), "FORBIDDEN", "侧栏凭据无效。")
                    result = s.bridge_action(self._parse())
                else:
                    require(same(self.headers.get("X-QuadBody-Launcher"), s.launcher), "FORBIDDEN", "启动凭据无效。")
                    require(self._parse() == {})
                    result = dict(key=s.ticket())
                s.last_seen = time.monotonic()
                return self._data(result)

            require((not origin or origin == [s.origin]) and
                    (url.path == "/" or self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin")),
                    "FORBIDDEN", "请从本机操控台打开。")
            if self.command == "GET":
                if url.path == "/":
                    return self._send(200, (PACKAGE / "index.html").read_bytes(), "text/html; charset=utf-8")
                if url.path == "/favicon.ico":
                    return self._send(204)
                if url.path == "/api/tree":
                    return self._projection()
                require(self._authorized(), "AUTH", BROWSER_ERROR)
                s.last_seen = time.monotonic()
                params = parse_qs(url.query, max_num_fields=8)
                lib = params.get("lib", [""])[0]
                require(lib in LIBS)
                if url.path == "/api/state":
                    return self._data(s.runtime.snapshot(lib))
                if url.path == "/api/capabilities":
                    # 返回当前接入能力，而不是把底层 CLI 的参数当作已验证能力。
                    return self._data(dict(library=lib, simulated=lib == "demo",
                                           members=[capabilities.describe(name, getattr(s.runtime, "cfg", {}).get(lib)) for name in capabilities.MEMBERS]))
                if url.path == "/api/events":
                    return self._notify(lib)
                if url.path == "/tree":
                    embed = params.get("embed") == ["1"]
                    return self._send(200, s.tree(lib, params.get("task", [""])[0], embed),
                                      "text/html; charset=utf-8", frame=embed)
                return self._send(404)
            require(origin == [s.origin] and not url.query, "FORBIDDEN", "请在操控台页面完成操作。")
            if url.path == "/api/session":
                key = self._parse().get("key")
                require(s.authorize(key) or self._authorized(), "AUTH", BROWSER_ERROR)
                s.last_seen = time.monotonic()
                return self._data(dict(csrf=s.csrf, library=s.runtime.common["library"]), session=True)
            require(self._authorized() and same(self.headers.get("X-QuadBody-CSRF"), s.csrf), "AUTH", BROWSER_ERROR)
            s.last_seen = time.monotonic()
            return self._post(url.path, self._parse())
        except StudioError as exc:
            status = {"AUTH": 401, "FORBIDDEN": 403, "MISSION_NOT_FOUND": 404, "STALE_VERSION": 409,
                      "REQUEST_CONFLICT": 409, "BUSY": 409}.get(exc.code, 400)
            return self._send(status, encoded(dict(ok=False, code=exc.code, message=exc.message)))
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
            return self._send(400, encoded(dict(ok=False, code="INVALID", message="输入无法识别，请核对字段后再试。")))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception:
            return self._send(503, encoded(dict(ok=False, code="BUSY", message="服务暂不可用，请刷新并核对最新状态。")))

    do_POST = do_GET = _handle

    def _projection(self):
        view = self.server.view_for(self.headers.get("X-QuadBody-View"))
        require(view is not None, "FORBIDDEN", "只读视图已过期。")
        previous = self.headers.get("If-None-Match")
        self.server.last_seen = time.monotonic()
        watched = self.headers.get("X-QuadBody-Watch") == "1"
        raw, tag = view.wait_for_change(previous) if previous and watched else view.payload()
        if tag == previous:
            return self._send(304, etag=tag)
        self._send(200, raw, etag=tag)

    def _notify(self, lib):
        s = self.server
        self._headers(200, "text/event-stream; charset=utf-8")
        last, sent = None, 0
        # 只发送变化提示，鉴权后的客户端再拉取对应库快照。断线由浏览器重连。
        while not s.closed.is_set():
            current = (revision(s.runtime, lib), s.changes, s.runtime.approval_version(lib))
            now = time.monotonic()
            if current != last or now - sent > 12:
                self.wfile.write(b"data: change\n\n" if current != last else b": keep-alive\n\n")
                self.wfile.flush()
                s.last_seen = sent = now
                last = current
            s.closed.wait(0.38)

    def _post(self, route, obj):
        s = self.server
        lib = obj.get("library")
        require(lib in LIBS)
        if route == "/api/draft":
            result = s.draft(lib, obj.get("key"))
        elif route == "/api/preferences":
            result = s.runtime.preferences(lib, obj.get("prefs"), obj.get("expected"))
            s.changes += 1
        elif route == "/api/picker":
            require(lib == "live" and s.picker.acquire(False), "BUSY", "请选择已经打开的文件夹窗口。")
            try:
                result = dict(path=choose_folder())
            finally:
                s.picker.release()
        elif route == "/api/quota":
            result = s.runtime.refresh_quota(lib)
            s.changes += 1
        elif route == "/api/command":
            request_id = obj.get("requestId")
            require(isinstance(request_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{12,80}", request_id)
                    and isinstance(obj.get("payload"), dict) and isinstance(obj.get("action"), str))
            result = s.runtime.command(lib, obj["action"], obj["payload"], request_id, obj.get("expected"))
            if obj["action"] == "delete":
                s.changes += 1
        else:
            return self._send(404)
        self._data(result)
