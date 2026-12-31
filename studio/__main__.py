"""启动或重用单个用户级操控台；不安装服务、不更改开机启动。"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import webbrowser

from .service import PACKAGE, Server
from .runtime import Runtime, save_json


def default_home():
    base = os.environ.get("QUADBODY_STUDIO_HOME")
    return Path(base or Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "QuadBody" / "Studio").resolve()


@contextlib.contextmanager
def exclusive(root):
    """进程终止自动解锁。不要删除其它进程正在使用的锁文件。"""
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (root / "service.lock").open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            acquire = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            release = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            acquire = lambda: fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            release = lambda: fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        try:
            acquire()
        except OSError:
            yield False
        else:
            try:
                yield True
            finally:
                release()


def browser(port, ticket):
    url = f"http://127.0.0.1:{port}/#key={ticket}"
    if not webbrowser.open(url, new=2):
        print("系统未能打开浏览器，请在 90 秒内手动打开以下一次性本机地址。不要转发：")
        print(url)


def reuse(home, launch, instance=None):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        try:
            data = json.loads((home / "browser.json").read_text("utf8"))
            if instance is not None and data.get("instance") != instance:
                print("另一份操控台已在运行，请先在原窗口退出。", file=sys.stderr)
                return False
            port, auth = data["port"], data["launcher"]
            if (type(port) is not int or not 1 <= port <= 65535 or
                    not re.fullmatch(r"[A-Za-z0-9_-]{43}", auth)):
                return False
            with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=2)) as conn:
                conn.request("POST", "/launcher", b"{}", headers={
                    "Content-Type": "application/json", "X-QuadBody-Launcher": auth})
                result = conn.getresponse()
                if result.status != 200:
                    return False
                key = json.loads(result.read(1024))["data"]["key"]
                if not re.fullmatch(r"[A-Za-z0-9_-]{43}", key):
                    return False
            if launch:
                browser(port, key)
            print("已连接当前操控台。", flush=True)
            return True
        except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException):
            time.sleep(0.2)
    return False


def main():
    parser = argparse.ArgumentParser(description="QuadBody Studio 本机操控台")
    parser.add_argument("--open", action="store_true", help="用默认浏览器打开操控台")
    parser.add_argument("--check", action="store_true", help="离线检查页面与入口文件，不访问任务库")
    parser.add_argument("--idle-minutes", type=int, default=30, help="无页面且无在途调用时的空闲退出时间；0 为不自动退出")
    parser.add_argument("--config-dir", type=Path, help="只复用已有内核配置与任务库，使用本副本的程序文件")
    args = parser.parse_args()
    files = ["index.html", "tree.html", "plugin/panel.html", "plugin/bridge.py", "../task_console/index.html",
             "../config.example.json", "../adapters.py", "../mesh_store.py"]
    if not all((PACKAGE / name).is_file() and (PACKAGE / name).stat().st_size > 0 for name in files):
        print("操控台文件不完整，请检查安装。", file=sys.stderr)
        return 1
    if args.check:
        print("STUDIO_FILES_OK")
        return 0
    home = default_home()
    folder = (args.config_dir or PACKAGE.parent).resolve()
    if args.config_dir and not (folder / "config.json").is_file():
        print("未找到指定的 config.json，未启动。", file=sys.stderr)
        return 1
    instance = hashlib.sha256(os.path.normcase(str(PACKAGE) + "|" + str(folder)).encode()).hexdigest()
    with exclusive(home) as acquired:
        if not acquired:
            if reuse(home, args.open, instance):
                return 0
            print("另一个操控台正在启动或退出，请稍后再试。", file=sys.stderr)
            return 1
        runtime = Runtime(home, config_dir=args.config_dir)
        session, private = home / "session.json", home / "browser.json"
        try:
            with Server(runtime) as server:
                port = server.server_port
                save_json(session, dict(port=port, bridge=server.bridge))
                save_json(private, dict(port=port, launcher=server.launcher, instance=instance))
                thread = threading.Thread(target=server.serve_forever, name="studio-http", daemon=True)
                thread.start()
                print(f"QuadBody Studio · 仅本机 127.0.0.1:{port} · Ctrl+C 退出", flush=True)
                try:
                    if args.open:
                        browser(port, server.ticket())
                    while thread.is_alive():
                        if runtime.busy() or server.picker.locked():
                            server.last_seen = time.monotonic()
                        if args.idle_minutes > 0 and time.monotonic() - server.last_seen > args.idle_minutes * 60:
                            break
                        thread.join(1)
                except KeyboardInterrupt:
                    print("停止接收新请求，等待在途调用收尾。", flush=True)
                finally:
                    server.closed.set()
                    server.shutdown()
        finally:
            for f in (session, private):
                f.unlink(missing_ok=True)
            runtime.close()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"操控台启动异常（{type(exc).__name__}），请检查本机配置、数据库和文件权限。", file=sys.stderr)
        raise SystemExit(1)
