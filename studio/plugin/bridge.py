"""QuadBody Studio 侧栏的 stdio 桥；仅允许摘要、草稿和已知页面链接。"""
import http.client
import json
import os
from pathlib import Path
import re
import sys

NAME = "QuadBody Studio"
VERSIONS = ("2025-11-25", "2025-06-18")
URI = "ui://quadbody-studio/panel.html"
MIME = "text/html;profile=mcp-app"
UI = "io.modelcontextprotocol/ui"
AGY = "com.google.antigravity/ui"
RESOURCE = {"name": NAME, "uri": URI, "mimeType": MIME}
PANEL = Path(__file__).resolve().with_name("panel.html")
MIB = 1024 * 1024


def obj(fields, optional=()):
    return dict(type="object", properties=fields, additionalProperties=False,
                required=[key for key in fields if key not in optional])


def string(size):
    return dict(type="string", maxLength=size)


LIB = dict(type="string", enum=["demo", "live"])
ID = dict(type="string", pattern="^[A-Za-z0-9_-]{1,80}$")
ACTOR = dict(type="string", enum=["claude", "gemini", "codex", "dsh"])
MEMBER = obj(dict(id=ACTOR, role=string(512), model=string(256), effort=string(80)))
DRAFT = obj(dict(
    title=string(256), goal=string(6000), criteria=string(4000), workspace=string(4096),
    mode=dict(type="string", enum=["read-only", "edit"]),
    allow=dict(type="array", items=string(4096), maxItems=128), controller=ACTOR,
    members=dict(type="array", items=MEMBER, minItems=1, maxItems=4),
    flow=dict(type="string", enum=["legacy", "leader_plan"]),
    leaderMode=dict(type="string", enum=["request", "assist", "full"]),
    analyst=ACTOR),
    ("flow", "leaderMode", "analyst"))
SCHEMAS = {
    "open": obj(dict(library=LIB, id=ID), ("library", "id")),
    "snapshot": obj(dict(library=LIB, since=dict(type="string", pattern="^[A-Za-z0-9_-]{1,100}$")), ("since",)),
    "state": obj(dict(library=LIB, since=dict(type="string", pattern="^[A-Za-z0-9_-]{1,100}$")), ("since",)),
    "capabilities": obj(dict(library=LIB)),
    "command": obj(dict(
        library=LIB,
        action=dict(type="string", maxLength=40),
        payload=dict(type="any_object"),
        requestId=dict(type="string", pattern="^[A-Za-z0-9_-]{12,80}$"),
        expected=dict(type="integer"),
    ), ("expected",)),
    "preferences": obj(dict(
        library=LIB,
        prefs=dict(type="any_object"),
        expected=dict(type="integer"),
    )),
    "quota": obj(dict(library=LIB)),
    "picker": obj(dict(library=LIB)),
    "draft": obj(dict(library=LIB, draft=DRAFT)),
    "link": obj(dict(library=LIB, id=ID, tree=dict(type="boolean"), auth=dict(type="boolean")), ("id", "tree", "auth"))
}
DESCRIPTIONS = {
    "open": "打开 QuadBody Studio 侧栏。可不传参数，或指定库及任务 ID。不执行任务。",
    "snapshot": "读取所选库的任务摘要。",
    "state": "读取所选库的完整操控台状态（仅侧栏界面内部使用）。",
    "capabilities": "读取各智能体权限能力矩阵（仅侧栏界面内部使用）。",
    "command": "执行侧栏用户确认的任务操作指令（仅侧栏界面内部使用）。",
    "preferences": "保存侧栏用户修改的本机偏好设置（仅侧栏界面内部使用）。",
    "quota": "刷新本机额度信息（仅侧栏界面内部使用）。",
    "picker": "呼出本机项目文件夹选择器（仅侧栏界面内部使用）。",
    "draft": "暂存一份未执行的草稿，由用户在本机浏览器核对。",
    "link": "获取本机控制台地址，不自动打开浏览器。",
}
NAMES = {"quadbody_" + op: op for op in SCHEMAS}


def valid(value, schema):
    """仅解释上方静态输入约束，不接受调用方指定的任意 schema。"""
    kind = schema["type"]
    if kind == "any_object":
        return isinstance(value, dict)
    if kind == "integer":
        return type(value) is int
    if kind == "object":
        fields = schema["properties"]
        return (isinstance(value, dict) and value.keys() <= fields.keys()
                and value.keys() >= set(schema["required"])
                and all(valid(v, fields[k]) for k, v in value.items()))
    if kind == "array":
        return (isinstance(value, list) and schema.get("minItems", 0) <= len(value) <= schema["maxItems"]
                and all(valid(v, schema["items"]) for v in value))
    if kind == "boolean":
        return type(value) is bool
    return (kind == "string" and isinstance(value, str) and "\0" not in value
            and ("maxLength" not in schema or len(value) <= schema["maxLength"])
            and ("enum" not in schema or value in schema["enum"])
            and ("pattern" not in schema or re.fullmatch(schema["pattern"], value) is not None))


def supports_panel(caps):
    extensions = caps.get("extensions")
    if not isinstance(extensions, dict):
        return False
    ui, agy = extensions.get(UI), extensions.get(AGY)
    if not isinstance(ui, dict) or not isinstance(agy, dict):
        return False
    entries = agy.get("entrypoints")
    types = ui.get("mimeTypes", [MIME])
    return (isinstance(entries, list) and "aux_pane" in entries
            and isinstance(types, list) and MIME in types)


def tools(panel):
    for name, op in NAMES.items():
        if op != "open" and not panel:
            continue
        tool = dict(name=name, description=DESCRIPTIONS[op], inputSchema=SCHEMAS[op])
        if panel and op == "open":
            tool["_meta"] = {"ui": {"resourceUri": URI}, AGY: {"entrypoints": [
                {"type": "aux_pane", "title": NAME, "tabKey": "resourceUri"}]}}
        elif panel:
            tool["_meta"] = {"ui": {"visibility": ["app"]}}
        yield tool


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def unique(pairs):
    result = dict(pairs)
    if len(pairs) != len(result):
        raise ValueError
    return result


def decode(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)


def bounded(stream, limit):
    raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError
    return raw


def session():
    home = Path(os.environ.get("QUADBODY_STUDIO_HOME") or
                Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "QuadBody" / "Studio")
    with (home / "session.json").open("rb") as stream:
        descriptor = decode(bounded(stream, 8192))
    port, key = descriptor["port"], descriptor["bridge"]
    if type(port) is not int or not 1 <= port <= 65535 or not re.fullmatch(r"[A-Za-z0-9_-]{43}", key):
        raise ValueError
    return port, key


# 主服务负责摘要化；这里再按层挑选字段，避免新加的私密字段意外进入侧栏。
PRIVATE = re.compile(
    r"(?i)[a-z]:[\\/]|\\|(?:^|[\s:：])/(?:[^/\s]|/)|file:|"
    r"\b(?:bearer\s+|(?:password|token|api[_-]?key|secret)\s*[:=]|sk-[a-z0-9_-]{16,})"
)


def select(row, fields):
    if not isinstance(row, dict):
        raise ValueError
    result = {}
    for key in fields.split():
        if key not in row:
            continue
        value = row[key]
        # 不允许在标量位置夹带对象。模型族可以包含斜杠，但不应有绝对路径。
        if key in ("models", "efforts", "deps"):
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise ValueError
            if any(PRIVATE.search(item) for item in value):
                raise ValueError
        elif isinstance(value, (list, dict)):
            raise ValueError
        elif isinstance(value, str) and key != "baseUrl" and PRIVATE.search(value):
            value = ""
        result[key] = value
    return result


def summary(data):
    result = select(data, "library baseUrl prefVersion setup legacyCount")
    prefs = select(data["prefs"], "theme reduceMotion library")
    prefs["agents"] = [select(a, "id enabled model effort") for a in data["prefs"]["agents"]]
    agents = [select(a, "id role model effort driver enabled available status reason models efforts")
              for a in data["agents"]]
    quota = [select(q, "id label source value remainingPercent updated") for q in data["quota"]]
    tasks = []
    for source in data["tasks"]:
        task = select(source, "id title controller mode version state created updated canComplete warning")
        members = [select(m, "id role model effort") for m in source["members"]]
        task.update(goal="", criteria="", workspace="", allow=[], members=members, items=[])
        for record in source["items"]:
            item = select(record, "id actor title state round model effort mode tokens elapsed deps prior")
            item.update(files=[], result="", error="")
            task["items"].append(item)
        tasks.append(task)
    result.update(defaultWorkspace="", agents=agents, tasks=tasks, prefs=prefs, quota=quota)
    return result


def checked(data, op, args, base):
    if not isinstance(data, dict):
        raise ValueError
    if op == "state":
        if data.get("library") != args["library"]:
            raise ValueError
        return data
    if op in ("capabilities", "command", "preferences", "quota", "picker"):
        return data
    if op == "snapshot":
        if data.get("baseUrl") != base or data.get("library") != args["library"]:
            raise ValueError
        version = data.get("revision")
        if version is not None and (not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", version)):
            raise ValueError
        if data.get("unchanged") is True:
            if not version or args.get("since") != version:
                raise ValueError
            return dict(library=args["library"], revision=version, unchanged=True)
        state = summary(data)
        if version:
            state["revision"] = version
        return state
    target = base + "?lib=" + args["library"]
    if op == "draft":
        if not re.fullmatch(re.escape(target) + r"&draft=[a-fA-F0-9]{32}", data["url"]):
            raise ValueError
        target = data["url"]
    else:
        if "id" in args:
            target += "&task=" + args["id"]
        if args.get("tree"):
            target += "&tree=1"
        if args.get("auth"):
            if not re.fullmatch(re.escape(target) + r"#key=[A-Za-z0-9_-]{20,64}", data.get("url", "")):
                raise ValueError
            target = data["url"]
        elif data.get("url") != target:
            raise ValueError
    return {"url": target}


class BridgeCallError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def local(op, args):
    port, key = session()
    # 固定主机、路径和方法，不使用代理，不跟随跳转，也不重试写操作请求。
    timeout = 190 if op == "picker" else 40 if op == "quota" else 15
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("POST", "/bridge", encode(dict(op=op, **args)),
                     {"X-QuadBody-Bridge": key, "Content-Type": "application/json"})
        with conn.getresponse() as response:
            reply = decode(bounded(response, 8 * MIB))
            if response.status != 200 or reply.get("ok") is not True:
                if isinstance(reply, dict) and isinstance(reply.get("message"), str):
                    raise BridgeCallError(str(reply.get("code") or "ERROR"), reply["message"])
                raise ValueError
    finally:
        conn.close()
    data = checked(reply["data"], op, args, f"http://127.0.0.1:{port}/")
    if key.encode() in encode(data):
        raise ValueError
    return data


def content(text, **fields):
    return dict(content=[dict(type="text", text=text)], **fields)


class ProtocolError(Exception):
    pass


def call(params, panel):
    name, args = params.get("name"), params.get("arguments", {})
    op = NAMES.get(name) if isinstance(name, str) else None
    if not op or (not panel and op != "open"):
        raise ProtocolError(-32602, "当前入口没有此工具。")
    if not valid(args, SCHEMAS[op]):
        return content("请核对库、任务编号或草稿字段。", isError=True)
    if op == "open":
        if not panel:
            return content("请在 Antigravity App 侧栏或本机浏览器打开 QuadBody Studio。")
        return content("已请求打开侧栏。", structuredContent=args)
    try:
        data = local(op, args)
    except BridgeCallError as exc:
        return content(exc.message, isError=True, structuredContent={"code": exc.code, "message": exc.message})
    except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return content("未取得有效响应，请检查本机控制台是否启动及版本是否匹配。", isError=True)
    message = {"snapshot": "摘要已更新。", "state": "状态已更新。", "capabilities": "能力矩阵已更新。",
               "command": "操作已提交。", "preferences": "偏好已保存。", "quota": "额度已刷新。",
               "picker": "已选择文件夹。", "draft": "草稿已保存，尚未执行。",
               "link": "本机链接已准备好。"}
    return content(message[op], structuredContent=data)


class Server:
    def __init__(self):
        self.panel = None

    def request(self, method, params):
        if not isinstance(params, dict):
            raise ProtocolError(-32602, "参数须为对象。")
        if method == "ping":
            return {}
        if method == "initialize":
            version, caps = params.get("protocolVersion"), params.get("capabilities")
            if self.panel is not None or not isinstance(version, str) or not isinstance(caps, dict):
                raise ProtocolError(-32602, "请检查初始化参数，重复连接需新建进程。")
            self.panel = supports_panel(caps)
            capabilities = {"tools": {}}
            if self.panel:
                capabilities["resources"] = {}
            return dict(protocolVersion=version if version in VERSIONS else VERSIONS[0],
                        capabilities=capabilities, serverInfo=dict(name="quadbody-studio", version="1.0.0"))
        if self.panel is None:
            raise ProtocolError(-32002, "请先初始化。")
        if method == "tools/list":
            return {"tools": list(tools(self.panel))}
        if method == "tools/call":
            return call(params, self.panel)
        if self.panel and method == "resources/list":
            return {"resources": [RESOURCE]}
        if self.panel and method == "resources/templates/list":
            return {"resourceTemplates": []}
        if self.panel and method == "resources/read":
            if params.get("uri") != URI:
                raise ProtocolError(-32002, "找不到该资源。")
            try:
                with PANEL.open("rb") as stream:
                    html = bounded(stream, 10 * MIB).decode()
            except (ValueError, OSError):
                raise ProtocolError(-32002, "侧栏页面缺失或无效，请检查插件包。") from None
            return {"contents": [dict(uri=URI, mimeType=MIME, text=html)]}
        raise ProtocolError(-32601, "当前入口不支持此方法。")

    def handle(self, raw):
        rid = None
        try:
            try:
                msg = decode(raw)
            except (ValueError, RecursionError):
                raise ProtocolError(-32700, "JSON 格式无效。") from None
            if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
                raise ProtocolError(-32600, "请求无效。")
            # 通知无需回复，尤其不能把无 id 的 tools/call 当成有效操作。
            if "id" not in msg:
                return None
            if type(msg["id"]) not in (str, int):
                raise ProtocolError(-32600, "请求编号无效。")
            rid = msg["id"]
            result = self.request(msg["method"], msg.get("params", {}))
            return encode(dict(jsonrpc="2.0", id=rid, result=result))
        except ProtocolError as exc:
            code, message = exc.args
        except Exception:
            # 任何意外异常都不得将原文、文件路径或会话信息写入宿主。
            code, message = -32603, "本次请求处理失败。"
        return json.dumps(dict(jsonrpc="2.0", id=rid, error=dict(code=code, message=message))).encode()


def main():
    server = Server()
    stream = sys.stdin.buffer
    while raw := stream.readline(MIB + 1):
        if len(raw) > MIB:
            while raw and not raw.endswith(b"\n"):
                raw = stream.readline(MIB + 1)
            raw = b""
        reply = server.handle(raw)
        if reply is not None:
            sys.stdout.buffer.write(reply + b"\n")
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        pass
