"""任务进度树：从一次只读 SQLite 快照还原分支，不建立或迁移业务表。"""

from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
import heapq
import json
import math
from pathlib import Path
import re
import sqlite3

from context_hub import sanitize_text
from mesh_store import _usage_values

START = "root"
END = "end"
WORK = {"QUEUED", "RUNNING", "READY_FOR_REVIEW", "ACCEPTED", "CHECK_REQUIRED", "REWORK_REQUESTED", "CANCELLED"}
TERMINAL_WORK = {"ACCEPTED", "REWORK_REQUESTED", "CANCELLED"}
NAMES = {
    "triage": "评估方案",
    "gather": "并行收集",
    "consult": "独立咨询",
    "context_ask": "引用追问",
    "handoff": "执行移交",
}


def value(raw, fallback):
    if isinstance(raw, type(fallback)):
        return raw
    try:
        x = json.loads(raw)
        return x if isinstance(x, type(fallback)) else fallback
    except (TypeError, ValueError, RecursionError):
        return fallback


def short(raw, limit=84):
    """只向界面投影简短标题，不返回提示词全文、会话、配置、工作区和文件内容。"""
    s = sanitize_text(str(raw or "")[:1200])
    s = re.sub(r"(?i)(?:[a-z]:[\\/]|/(?:home|users|mnt)/)[^\s，；。]+", "[本机路径]", s)
    s = re.sub(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}", "[邮箱]", s)
    s = re.sub(r"(?i)(?:token|password|secret|api[_-]?key)\s*[:=]\s*[\w./+=-]+", "[已隐藏]", s)
    s = " ".join(s.split())
    return s[:limit] + ("…" if len(s) > limit else "")


def number(v):
    return int(v) if type(v) in (float, int) and 0 <= v <= 10**20 else 0


def ms(v):
    return number(v) // 1_000_000


def duration(v):
    return v if type(v) in (int, float) and 0 <= v < 1e11 and math.isfinite(v) else None


def graph(m, items, events, calls, leases, consult_ids=None):
    """节点是实际工作项；只用显式依赖与返工事件连边，轮次不代表依赖。"""
    mid = m["mission_id"]
    entry, owner = short(m.get("entry_agent"), 42), short(m.get("controller"), 42)
    start = ms(m.get("created_ns"))
    update = ms(m.get("updated_ns"))
    timeline, nodes, edges, warnings = [], [], [], []
    keys = {w["item_id"]: "w:" + w["item_id"] for w in items}
    states = {keys[w["item_id"]]: w.get("state") for w in items}
    if not start:
        warnings.append("缺少主任务创建时间")
    by_id, seen_events, children = defaultdict(list), defaultdict(set), defaultdict(list)
    previous = {}
    original = owner
    for ev in events:
        data = value(ev.get("detail_json"), {})
        kind = ev.get("event_type", "")
        at = ms(ev.get("ts_ns"))
        key = keys.get(ev.get("item_id"))
        if kind == "MISSION_CREATED":
            original = short(data.get("controller") or original, 42)
        if kind == "ITEM_REWORK_CREATED":
            src = keys.get(str(data.get("previous_item_id")))
            dst = keys.get(str(data.get("new_item_id")))
            if src and dst and src != dst and dst not in previous:
                previous[dst] = src
                children[src].append(dst)
                edges.append({"from": src, "to": dst, "kind": "rework"})
                key = dst
            else:
                warnings.append("返工记录缺少有效的前后节点，未推测连线")
        if not key and ev.get("item_id"):
            warnings.append("存在未匹配到工作项的事件")
        if kind == "CONTROLLER_HANDOFF":
            key = "h:" + str(ev.get("seq"))
            a, b = short(data.get("from") or ev.get("actor"), 42), short(data.get("to"), 42)
            nodes.append(
                dict(
                    id=key,
                    type="handoff",
                    title="移交主控",
                    actor=b,
                    sender=a,
                    state="HANDOFF",
                    time=at,
                    notices=[],
                )
            )
        event = dict(kind=short(kind, 60), actor=short(ev.get("actor"), 36), time=at, node=key)
        if kind == "CONSULT":
            event["target"] = short(data.get("to"), 36)
            event["_call"] = (consult_ids or {}).get(str(data.get("question_msg_id")))
        timeline.append(event)
        if key:
            seen_events[key].add(kind)
            by_id[key].append(event)
        update = max(update, at)
    nodes.insert(
        0,
        dict(
            id=START,
            type="root",
            state="START",
            title="创建任务",
            actor=original or entry,
            sender=entry,
            time=start,
            notices=[],
        ),
    )
    for w in items:
        k = keys[w["item_id"]]
        st = w.get("state")
        at = ms(w.get("created_ns"))
        until = ms(w.get("updated_ns"))
        update = max(update, until)
        notices = []
        if st not in WORK:
            notices.append("状态缺失或未知")
        deps, waiting = [], []
        raw_deps = value(w.get("depends_on"), [])
        if not raw_deps and re.sub(r"\s+", "", str(w.get("depends_on") or "")) not in ("", "[]"):
            notices.append("依赖字段不完整")
        for dep in raw_deps:
            src = keys.get(str(dep))
            if not src or src == k:
                notices.append("缺少有效的前置任务")
            elif src not in deps:
                deps.append(src)
                if src != previous.get(k):
                    edges.append(dict(kind="depends", **{"from": src, "to": k}))
                if states[src] not in ("READY_FOR_REVIEW", "ACCEPTED"):
                    waiting.append(src)
        if st == "ACCEPTED" and "ITEM_ACCEPTED" not in seen_events[k]:
            notices.append("缺少验收事件，未计入确认进度")
        if st == "REWORK_REQUESTED" and len(children.get(k, [])) != 1:
            notices.append("返工后继记录缺失或不唯一")
        if number(w.get("rework_count")) and k not in previous:
            notices.append("缺少返工来源，未推测连线")
        if k in children and st != "REWORK_REQUESTED":
            notices.append("历史返工状态不一致")
        if not at:
            notices.append("缺少创建时间")
        reason = re.match(r"[A-Z][A-Z0-9_]{1,60}", str(w.get("error_reason") or ""))
        nodes.append(
            dict(
                id=k,
                type="work",
                actor=short(w.get("executor"), 42),
                sender=short(w.get("assigned_by"), 42),
                title=short(w.get("brief") or w.get("role_desc") or "未命名子任务", 100),
                state=st or "UNKNOWN",
                time=at,
                updated=until,
                mode=w.get("mode"),
                model=short(w.get("model"), 60),
                effort=short(w.get("effort"), 15),
                round=number(w.get("round_no")),
                deps=deps,
                waiting=waiting,
                prior=previous.get(k),
                events=by_id[k],
                notices=notices,
                reason=reason[0] if reason else "",
                elapsed=duration(w.get("elapsed")),
                tokens=_usage_values(w.get("usage_json"))["total_tokens"],
                reviewed=short(w.get("reviewed_by"), 42),
                changes=len(value(w["changed_files"], [])) if w.get("changed_files") is not None else None,
            )
        )
    active_calls = 0
    for c in calls:
        when = ms(c.get("started_ns"))
        active_calls += int(c["state"] == "RUNNING")
        update = max(update, when)
        nodes.append(
            dict(
                id="c:" + str(c["call_id"]),
                type="call",
                title=NAMES.get(c["kind"], "辅助调用"),
                actor=short(c.get("executor"), 42),
                time=when,
                state=c["state"],
                notices=[],
                elapsed=duration(c.get("elapsed")),
                tokens=_usage_values(c.get("usage_json"))["total_tokens"],
            )
        )
    # 兼容升级前后混合任务。旧数据只有消息和事件，新版有独立调用编号。
    tracked = {n["id"][2:]: n for n in nodes if n["type"] == "call"}
    for i, e in enumerate(timeline):
        if e["kind"] != "CONSULT":
            continue
        node = tracked.get(e.pop("_call", None))
        if node is None:
            node = dict(
                id="q:" + str(i),
                type="call",
                title="历史咨询",
                actor=e.get("target") or e["actor"],
                time=e["time"],
                state="RECORDED",
                notices=[],
            )
            nodes.append(node)
        node["sender"] = e["actor"]
        e["node"] = node["id"]
        node.setdefault("events", []).append(e)
    # 用事件时间稳定排序；被返工重指到较晚创建的前置项需要拓扑修正。
    ordered = [nodes[0]]
    lookup = {x["id"]: x for x in nodes}
    after = defaultdict(list)
    degree = Counter()
    for edge in edges:
        after[edge["from"]].append(edge["to"])
        degree[edge["to"]] += 1
    queue = [(x["time"], x["id"]) for x in nodes[1:] if not degree[x["id"]]]
    heapq.heapify(queue)
    while queue:
        _, k = heapq.heappop(queue)
        ordered.append(lookup[k])
        for key in after[k]:
            degree[key] -= 1
            if not degree[key]:
                heapq.heappush(queue, (lookup[key]["time"], key))
    unresolved = {k for k, v in degree.items() if v}
    if unresolved:
        warnings.append("依赖存在环或断链，相关节点按记录显示")
        for k in sorted(unresolved):
            lookup[k]["notices"].append("依赖拓扑异常")
            ordered.append(lookup[k])
        edges = [e for e in edges if e["from"] not in unresolved]
    for n in ordered:
        if n["type"] == "work":
            if n.get("deps") and any(key in unresolved for key in n["deps"]):
                n["notices"].append("前置关系待核查")
        if n["notices"]:
            warnings.extend(n["notices"])
        if n["type"] == "work":
            # 已被下游取用的依赖按当时的派单规则判定，仍保留上游打回/未核验信息。
            n["verified"] = n["state"] == "ACCEPTED" and not n["notices"] and n["id"] not in children
            if n["state"] == "ACCEPTED" and not n["verified"]:
                n["state"] = "UNVERIFIED"
    gate = m.get("upgrade_gate_state") or "NOT_APPLICABLE"
    gated = gate in ("PENDING_USER_APPROVAL", "TRIAGE_REQUIRED")
    leaves = [
        x for x in ordered if x["type"] == "work" and x["state"] != "CANCELLED" and x["id"] not in children
    ]
    counts = Counter(x["state"] for x in leaves)
    valid = sum(x["verified"] for x in leaves)
    terminal = m["state"] == "COMPLETED"
    blocked = bool(any(s not in TERMINAL_WORK for s in states.values()) or gated or active_calls or leases)
    if terminal and blocked:
        warnings.insert(0, "历史任务已标为完成，但仍有未解决的工作项或审批")
    if terminal and not any(e["kind"] == "MISSION_COMPLETED" for e in timeline):
        warnings.append("缺少主任务完结事件")
    if terminal and any(x["type"] == "call" and x["state"] in ("FAILED", "INTERRUPTED") for x in ordered):
        warnings.append("有失败或中断的辅助调用，请核对实际结果")
    if terminal and items and not leaves:
        warnings.append("没有可确认的有效验收项")
    verified = terminal and not blocked and valid == len(leaves) and not warnings
    status = "INCONSISTENT" if terminal and not verified else m["state"]
    needs = sum(
        bool(n["notices"])
        or n["state"] in ("CHECK_REQUIRED", "READY_FOR_REVIEW", "UNVERIFIED", "FAILED", "INTERRUPTED")
        for n in ordered
    ) + int(gated)
    if m["state"] == "CANCELLED":
        needs = 0
    elif warnings and not needs:
        needs = 1
    if terminal and not verified and not warnings:
        warnings.append("主任务已完结，仍有未确认的分支")
        needs = max(1, needs)
    for n in ordered[1:]:
        if (
            n["type"] in ("work", "call")
            and not n.get("deps")
            and not n.get("prior")
            and not any(any(t in msg for t in ("前置", "依赖", "返工来源")) for msg in n["notices"])
        ):
            edges.append({"from": START, "to": n["id"], "kind": "branch"})
    ordered.append(dict(id=END, type="end", state=status, title="主任务", actor=owner, time=update, notices=[]))
    members = list(
        dict.fromkeys(
            [short(x, 42) for x in value(m.get("allowed_members"), []) if x]
            + [n["actor"] for n in ordered if n["actor"]]
        )
    )
    # 计量覆盖包含历史轮次和辅助调用，不把未知值当 0。
    measured = [
        n
        for n in ordered
        if n["type"] in ("work", "call")
        and n["state"] not in ("QUEUED", "RUNNING")
        and (n["state"] != "CANCELLED" or n.get("tokens") is not None)
    ]
    known = [x["tokens"] for x in measured if x.get("tokens") is not None]
    return dict(
        id=short(mid, 128),
        title=short(m.get("title") or m.get("goal") or mid),
        owner=owner,
        entry=entry,
        members=members,
        state=status,
        gate=gate,
        verified=bool(verified),
        time=update,
        start=start,
        blocked=blocked,
        leases=len(leases),
        warnings=list(dict.fromkeys(warnings)),
        summary=dict(
            accepted=valid,
            total=len(leaves),
            needs=needs,
            measured=len(measured),
            known=len(known),
            tokens=sum(known),
            pending=counts["READY_FOR_REVIEW"],
            check=counts["CHECK_REQUIRED"],
            running=counts["RUNNING"] + active_calls,
            queued=counts["QUEUED"],
            reworks=len(previous),
            calls=sum(n["type"] == "call" for n in ordered),
        ),
        nodes=ordered,
        edges=edges,
        timeline=timeline,
    )


def snapshot(path: Path, mission=None):
    """只读打开；缺库不建库，任务运行中也只读取同一事务的视图。"""
    if not path.is_file():
        if mission:
            raise ValueError("未找到指定任务")
        return {"missions": [], "missing": True}

    # 没有活跃日志时用不可变视图，避免只为查看一个静止的 WAL 库就产生 -wal/-shm。
    # 若检查期间有人开始写，抛弃这次读取，按最新文件状态重试。活跃 WAL 由 SQLite 自己处理。
    def stamp():
        state = []
        for f in (path, Path(str(path) + "-wal"), Path(str(path) + "-journal")):
            try:
                st = f.stat()
                state.append((st.st_ino, st.st_size, st.st_mtime_ns))
            except FileNotFoundError:
                state.append(None)
        return state

    for _ in range(3):
        before = stamp()
        busy = any(f and f[1] for f in before[1:])
        try:
            data = _snapshot(path, mission, immutable=not busy)
        except (sqlite3.Error, ValueError):
            if not busy and before != stamp():
                continue
            raise
        if busy or before == stamp():
            return data
    raise sqlite3.OperationalError("任务库正在写入，请稍后重试")


def _snapshot(path: Path, mission, immutable):
    uri = path.resolve().as_uri() + ("?mode=ro&immutable=1" if immutable else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        tables = {x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "missions" not in tables:
            if mission:
                raise ValueError("未找到指定任务")
            return {"missions": [], "missing": True}
        columns = {
            k: {x[1] for x in db.execute("PRAGMA table_info(" + k + ")")}
            for k in ("work_items", "events", "messages", "mesh_calls", "file_leases")
            if k in tables
        }

        def rows(name, fields, mid, order=""):
            if name not in tables:
                return []
            available = columns[name]
            if "mission_id" not in available:
                return []
            if order and "seq" not in available:
                order = ""
            projection = fields.split()
            if projection[0] not in available:
                return []
            cols = ", ".join(f for f in projection if f in available)
            return [
                dict(row)
                for row in db.execute(
                    "SELECT " + cols + " FROM " + name + " WHERE mission_id=?" + order, (mid,)
                )
            ]

        result = []
        fields = {x[1] for x in db.execute("PRAGMA table_info(missions)")}
        if not {"mission_id", "state"} <= fields:
            raise ValueError("任务表缺少必要字段")
        wanted = "mission_id title goal entry_agent controller state created_ns updated_ns upgrade_gate_state allowed_members"
        cols = ", ".join(f for f in wanted.split() if f in fields)
        query = "SELECT " + cols + " FROM missions"
        for row in db.execute(
            query + (" WHERE mission_id=?" if mission else ""), (mission,) if mission else ()
        ):
            key = row["mission_id"]
            items = rows(
                "work_items",
                "item_id round_no executor assigned_by brief role_desc mode state depends_on "
                "model effort rework_count error_reason reviewed_by changed_files usage_json elapsed created_ns updated_ns",
                key,
            )
            events = rows("events", "seq actor item_id event_type detail_json ts_ns", key, " ORDER BY seq")
            calls = rows("mesh_calls", "call_id executor kind state started_ns elapsed usage_json", key)
            leases = {r["item_id"] for r in rows("file_leases", "item_id", key)}
            consults = {}
            if calls and {"mission_id", "msg_id", "kind", "meta_json"} <= columns.get("messages", set()):
                for msg_id, raw in db.execute(
                    "SELECT msg_id,meta_json FROM messages WHERE mission_id=? AND kind='consult'", (key,)
                ):
                    cid = value(raw, {}).get("mesh_call_id")
                    if isinstance(cid, str):
                        consults[msg_id] = cid
            result.append(graph(dict(row), items, events, calls, leases, consults))
    if mission and not result:
        raise ValueError("未找到指定任务")
    return {"missions": sorted(result, key=lambda x: x["time"], reverse=True), "missing": False}


def sample():
    """有明确标记的内存示例；不写入用户库。"""
    start = 1781575200000000000

    def ts(n):
        return start + n * 60_000_000_000

    m = dict(
        mission_id="DEMO-01",
        title="数据导出功能 · 上线验收",
        entry_agent="dsh",
        controller="gemini",
        state="ACTIVE",
        created_ns=start,
        updated_ns=ts(19),
        allowed_members=["dsh", "gemini", "codex", "claude"],
    )
    items, events = [], []

    def event(n, kind, actor, key=None, **detail):
        events.append(
            dict(
                seq=len(events) + 1, ts_ns=ts(n), actor=actor, event_type=kind, item_id=key, detail_json=detail
            )
        )

    event(0, "MISSION_CREATED", "dsh", controller="dsh")
    event(1, "CONTROLLER_HANDOFF", "dsh", **{"from": "dsh", "to": "gemini"})

    def work(i, who, label, state, minute, until, deps=(), turn=1, retry=0, cost=None):
        w = dict(
            item_id=i,
            executor=who,
            brief=label,
            state=state,
            created_ns=ts(minute),
            updated_ns=ts(until),
            mode="edit" if who == "codex" else "read-only",
            round_no=turn,
            rework_count=retry,
            assigned_by="gemini",
            depends_on=list(deps),
            usage_json={"total_tokens": cost},
            effort="medium",
            changed_files=["feature.py"] if who == "codex" and cost else [],
            elapsed=(until - minute) * 60 - 29.34 if cost else None,
            model={"codex": "工程模型", "claude": "审美模型", "gemini": "协调模型", "dsh": "复核模型"}[who],
        )
        items.append(w)
        event(minute, "ITEM_QUEUED", "gemini", i)
        if state != "QUEUED":
            event(minute, "ITEM_RUNNING", who, i)
        if state in ("ACCEPTED", "READY_FOR_REVIEW", "REWORK_REQUESTED"):
            event(until - 1, "READY_FOR_REVIEW", who, i)
        if state == "ACCEPTED":
            w["reviewed_by"] = "gemini"
            event(until, "ITEM_ACCEPTED", "gemini", i)

    work("a", "gemini", "拆分需求与验收标准", "ACCEPTED", 2, 4, cost=1650)
    work("b", "codex", "接通导出接口与进度反馈", "ACCEPTED", 5, 11, ["a"], cost=3420)
    work("c", "claude", "检查界面层次与颜色对比", "REWORK_REQUESTED", 6, 10, ["a"], cost=1930)
    work("d", "dsh", "核对空状态和异常提示", "ACCEPTED", 7, 13, ["a"], cost=1210)
    work("e", "claude", "复核深浅主题下的可读性", "READY_FOR_REVIEW", 10, 15, ["a"], turn=2, retry=1, cost=970)
    event(10, "ITEM_REWORK_CREATED", "gemini", "e", previous_item_id="c", new_item_id="e")
    work("f", "codex", "串联导出与错误恢复流程", "RUNNING", 14, 18, ["b", "d"], turn=2)
    work("g", "dsh", "整体验收与回归测试", "QUEUED", 16, 16, ["e", "f"], turn=2)
    return graph(m, items, sorted(events, key=lambda x: x["ts_ns"]), [], [])


def examples():
    """用于离线演示的固定样例。每条数据都由同一图生成逻辑产出。"""
    first = sample()
    base = first["start"] * 1_000_000
    demo = [first]
    for i, (label, state, lead, actor, job, ws) in enumerate(
        [
            ("批量处理异常排查", "ACTIVE", "gemini", "dsh", "核对异常文件范围", "CHECK_REQUIRED"),
            ("更新快速开始文档", "COMPLETED", "dsh", "codex", "校验部署步骤与命令", "ACCEPTED"),
            ("首页布局评审", "PAUSED", "codex", "claude", "复核小屏下的布局层次", "QUEUED"),
            ("历史任务 · 回执核对", "COMPLETED", "dsh", "gemini", "复查缺失的确认记录", "READY_FOR_REVIEW"),
        ],
        2,
    ):
        t = base - i * 3700 * 10**9
        m = dict(
            mission_id=f"DEMO-{i:02d}",
            title=label,
            state=state,
            entry_agent=lead,
            controller=lead,
            allowed_members=[lead, actor],
            created_ns=t,
            updated_ns=t + 320 * 10**9,
        )
        item = dict(
            item_id="demo-work-" + str(i),
            executor=actor,
            assigned_by=lead,
            round_no=1,
            brief=job,
            mode="read-only",
            state=ws,
            created_ns=t + 10**9,
            updated_ns=t + 280 * 10**9,
        )
        if ws == "CHECK_REQUIRED":
            item["error_reason"] = "OUTSIDE_FILES_CHANGED"
        if ws == "ACCEPTED":
            item["reviewed_by"] = lead
        evs = [("MISSION_CREATED", lead), ("ITEM_QUEUED", lead)]
        if ws != "QUEUED":
            evs.append(("ITEM_RUNNING", actor))
        if ws in ("ACCEPTED", "READY_FOR_REVIEW"):
            evs.append(("READY_FOR_REVIEW", actor))
        if ws == "ACCEPTED":
            evs.append(("ITEM_ACCEPTED", lead))
        if ws == "CHECK_REQUIRED":
            evs.append(("CHECK_REQUIRED", actor))
        if state != "ACTIVE":
            evs.append(("MISSION_" + state, lead))
        events = [
            dict(
                seq=n + 1,
                event_type=k,
                actor=a,
                ts_ns=t + n * 50 * 10**9,
                item_id=None if k.startswith("MISSION") else item["item_id"],
            )
            for n, (k, a) in enumerate(evs)
        ]
        demo.append(graph(m, [item], events, [], []))
    return {"missions": demo, "missing": False, "source": "demo", "schema": 1}


def read_dashboard(db_path: Path, mission=None, demo=False):
    if demo:
        d = examples()
        if mission:
            d["missions"] = [m for m in d["missions"] if m["id"] == mission]
            if not d["missions"]:
                raise ValueError("示例中没有该任务")
        return d
    return {"source": "local", "schema": 1, **snapshot(db_path, mission)}
