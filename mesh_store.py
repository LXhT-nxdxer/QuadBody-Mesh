"""去中心化多智能体协作内核：SQLite 持久化状态机、消息总线与文件互斥租约。

已吸收 QB-02 与 Q3（DSH 独立代码审查）全部边界加固：
1. 短事务 BEGIN IMMEDIATE + 条件 UPDATE (CAS) 校验 rowcount，消除 TOCTOU。
2. 独立保存不可变 user_allowed_members 与可扩编 allowed_members；用户原始范围永久可审计。
3. 引入 controller_epoch（主控转移时递增）与单调递增子任务 epoch（返工续增不归零），阻断旧主控与旧轮次晚到回执。
4. 文件租约锁拒绝 Windows 尾点/尾空格绕过；过期但仍 RUNNING 的锁绝不直接删锁双写，须显式 reconcile。
5. 调用链与深度入库持久化；返工校验 ACTIVE 且自动重指下游 QUEUED 依赖；回执通过仅进入 READY_FOR_REVIEW。
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path, PurePosixPath
import sqlite3
import time
import unicodedata
import uuid

MISSION_STATES = ("ACTIVE", "PAUSED", "COMPLETED", "CANCELLED")
UPGRADE_GATE_STATES = (
    "NOT_APPLICABLE",
    "TRIAGE_REQUIRED",
    "PENDING_USER_APPROVAL",
    "APPROVED_UPGRADE",
    "APPROVED_CUSTOM",
    "KEEP_DEFAULT",
    "LIGHT_NO_CHANGE",
)
ITEM_STATES = (
    "QUEUED",
    "RUNNING",
    "READY_FOR_REVIEW",
    "ACCEPTED",
    "REWORK_REQUESTED",
    "CHECK_REQUIRED",
    "CANCELLED",
)
MODES = ("read-only", "edit")
REVIEW = "READY_FOR_REVIEW"

RECEIPT_REQUIRED = dict(
    mission_id=str,
    item_id=str,
    round_no=int,
    epoch=int,
    executor=str,
    exit_code=int,
    status=str,
    evidence=str,
)
RECEIPT_OPTIONAL = dict(
    error=str,
    partial_failure=bool,
    changed_files=list,
    outside_files=list,
)


class MeshError(ValueError):
    """带明确错误码的内核状态错误。"""

    def __init__(self, code: str, message: str, detail: dict | None = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.detail = detail or {}


@dataclass(frozen=True)
class ExpectedReceipt:
    mission_id: str
    item_id: str
    round_no: int
    epoch: int
    executor: str


def parse_strict_json(raw: str) -> dict:
    """严格解析 JSON，拒绝重名键覆盖。"""
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("JSON 包含重复键")
        return obj

    parsed = json.loads(raw, object_pairs_hook=unique)
    if type(parsed) is not dict:
        raise ValueError("JSON 顶层必须为对象")
    return parsed


def check_receipt(expected: ExpectedReceipt, receipt: dict) -> str:
    """严格校验回执；准入通过仅返回 READY_FOR_REVIEW。"""
    if type(expected) is not ExpectedReceipt or type(receipt) is not dict:
        return "TYPE_INVALID"
    if RECEIPT_REQUIRED.keys() - receipt.keys():
        return "FIELD_MISSING"
    schema = RECEIPT_REQUIRED | RECEIPT_OPTIONAL
    if receipt.keys() - schema.keys():
        return "FIELD_UNKNOWN"
    if any(type(val) is not schema[k] for k, val in receipt.items()):
        return "TYPE_INVALID"
    for field_name, reason in (
        ("mission_id", "MISSION_MISMATCH"),
        ("item_id", "ITEM_MISMATCH"),
        ("round_no", "ROUND_MISMATCH"),
        ("epoch", "EPOCH_MISMATCH"),
        ("executor", "ACTOR_MISMATCH"),
    ):
        if receipt[field_name] != getattr(expected, field_name):
            return reason
    if receipt["exit_code"] != 0:
        return "EXIT_NONZERO"
    if receipt["status"] != "done":
        return "STATUS_NOT_DONE"
    if receipt.get("partial_failure") or receipt.get("error"):
        return "FAILURE_FLAG"
    if receipt.get("outside_files"):
        return "OUTSIDE_FILES_CHANGED"
    if not any(unicodedata.category(c)[0] in "LNPS" for c in receipt["evidence"]):
        return "EVIDENCE_EMPTY"
    return REVIEW


def normalize_rel_path(path_str: str) -> str:
    """规范化项目内相对路径，禁止路径穿越、绝对路径与 Windows 尾点/尾空格绕过。"""
    if type(path_str) is not str or not path_str.strip():
        raise MeshError("INVALID_PATH", "文件路径不能为空")
    if path_str != path_str.strip():
        raise MeshError("INVALID_PATH", f"路径首尾不允许含空白字符：{path_str!r}")
    text = path_str.replace("\\", "/")
    if text == "*":
        return "*"
    if text.startswith("/") or (len(text) >= 2 and text[1] == ":") or "\x00" in text:
        raise MeshError("INVALID_PATH", f"不允许绝对路径或非法字符：{path_str}")
    raw_parts = [p for p in text.split("/") if p not in ("", ".")]
    if not raw_parts:
        raise MeshError("INVALID_PATH", f"无效路径：{path_str}")
    cleaned: list[str] = []
    for seg in raw_parts:
        if seg == ".." or seg.endswith((".", " ")) or seg.startswith(" "):
            raise MeshError("INVALID_PATH", f"不允许路径穿越或含尾点/首尾空格分量：{path_str}")
        cleaned.append(seg)
    return "/".join(PurePosixPath(*cleaned).parts)


def paths_conflict(p1: str, p2: str) -> bool:
    """判断两个规范化相对路径或目录前缀是否存在写入冲突（Windows 忽略大小写）。"""
    a = normalize_rel_path(p1).lower()
    b = normalize_rel_path(p2).lower()
    if a == "*" or b == "*":
        return True
    if a == b:
        return True
    return a.startswith(b + "/") or b.startswith(a + "/")


def _init_schema(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE IF NOT EXISTS missions (
            mission_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            goal TEXT NOT NULL,
            workspace TEXT NOT NULL,
            preset TEXT NOT NULL,
            entry_agent TEXT NOT NULL,
            controller TEXT NOT NULL,
            controller_epoch INTEGER NOT NULL DEFAULT 1,
            user_allowed_members TEXT NOT NULL,
            allowed_members TEXT NOT NULL,
            allow_expand INTEGER NOT NULL,
            roles_json TEXT NOT NULL,
            upgrade_gate_state TEXT NOT NULL DEFAULT 'NOT_APPLICABLE',
            upgrade_plan_json TEXT NOT NULL DEFAULT '{}',
            state TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            created_ns INTEGER NOT NULL,
            updated_ns INTEGER NOT NULL
        )"""
    )
    # 兼容已有历史 SQLite 数据库：自动无损补齐 3+ 协同评估闸门新列
    existing_cols = {r[1] for r in db.execute("PRAGMA table_info(missions)")}
    if "upgrade_gate_state" not in existing_cols:
        db.execute("ALTER TABLE missions ADD COLUMN upgrade_gate_state TEXT NOT NULL DEFAULT 'NOT_APPLICABLE'")
    if "upgrade_plan_json" not in existing_cols:
        db.execute("ALTER TABLE missions ADD COLUMN upgrade_plan_json TEXT NOT NULL DEFAULT '{}'")
    db.execute(
        """CREATE TABLE IF NOT EXISTS work_items (
            item_id TEXT PRIMARY KEY,
            mission_id TEXT NOT NULL,
            round_no INTEGER NOT NULL,
            rework_count INTEGER NOT NULL DEFAULT 0,
            controller_epoch INTEGER NOT NULL DEFAULT 1,
            executor TEXT NOT NULL,
            assigned_by TEXT NOT NULL,
            mode TEXT NOT NULL,
            role_desc TEXT NOT NULL DEFAULT '',
            brief TEXT NOT NULL,
            brief_hash TEXT NOT NULL,
            allow_paths TEXT NOT NULL,
            model TEXT,
            effort TEXT,
            depends_on TEXT NOT NULL,
            call_chain TEXT NOT NULL DEFAULT '[]',
            call_depth INTEGER NOT NULL DEFAULT 0,
            epoch INTEGER NOT NULL DEFAULT 0,
            state TEXT NOT NULL,
            receipt_json TEXT,
            evidence TEXT,
            changed_files TEXT NOT NULL DEFAULT '[]',
            outside_files TEXT NOT NULL DEFAULT '[]',
            changed_hashes TEXT NOT NULL DEFAULT '{}',
            error_reason TEXT,
            review_note TEXT,
            reviewed_by TEXT,
            job_id TEXT,
            elapsed REAL,
            usage_json TEXT,
            pid INTEGER,
            created_ns INTEGER NOT NULL,
            updated_ns INTEGER NOT NULL,
            FOREIGN KEY(mission_id) REFERENCES missions(mission_id)
        )"""
    )
    # 记录非派单调用的生命周期，不保存提问、内容或账号；不改写旧任务。
    db.execute(
        """CREATE TABLE IF NOT EXISTS mesh_calls (
            call_id TEXT PRIMARY KEY, mission_id TEXT, kind TEXT NOT NULL,
            executor TEXT NOT NULL, state TEXT NOT NULL, started_ns INTEGER NOT NULL,
            elapsed REAL, usage_json TEXT
        )"""
    )
    db.execute("CREATE INDEX IF NOT EXISTS idx_calls_mission ON mesh_calls(mission_id, state)")
    existing_item_cols = {r[1] for r in db.execute("PRAGMA table_info(work_items)")}
    if "changed_hashes" not in existing_item_cols:
        db.execute("ALTER TABLE work_items ADD COLUMN changed_hashes TEXT NOT NULL DEFAULT '{}'")
    db.execute(
        """CREATE INDEX IF NOT EXISTS idx_work_items_mission
           ON work_items(mission_id, round_no, executor)"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS messages (
            msg_id TEXT PRIMARY KEY,
            mission_id TEXT NOT NULL,
            item_id TEXT,
            kind TEXT NOT NULL,
            sender TEXT NOT NULL,
            recipient TEXT NOT NULL,
            content TEXT NOT NULL,
            meta_json TEXT NOT NULL DEFAULT '{}',
            ts_ns INTEGER NOT NULL
        )"""
    )
    db.execute(
        """CREATE INDEX IF NOT EXISTS idx_messages_mission
           ON messages(mission_id, ts_ns)"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS file_leases (
            workspace TEXT NOT NULL,
            rel_path TEXT NOT NULL,
            mission_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            holder TEXT NOT NULL,
            epoch INTEGER NOT NULL,
            acquired_ns INTEGER NOT NULL,
            expires_ns INTEGER NOT NULL,
            PRIMARY KEY(workspace, rel_path)
        )"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS events (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            mission_id TEXT NOT NULL,
            item_id TEXT,
            actor TEXT NOT NULL,
            event_type TEXT NOT NULL,
            detail_json TEXT NOT NULL,
            ts_ns INTEGER NOT NULL
        )"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS ephemeral_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mission_id TEXT NOT NULL,
            agent TEXT NOT NULL,
            session_id TEXT NOT NULL,
            source_agent TEXT NOT NULL DEFAULT '',
            source_session_id TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            created_ns INTEGER NOT NULL,
            cleaned_ns INTEGER
        )"""
    )
    db.execute(
        """CREATE INDEX IF NOT EXISTS idx_ephemeral_mission
           ON ephemeral_sessions(mission_id, status)"""
    )


@contextmanager
def transaction(db_path: Path | str | sqlite3.Connection):
    """短事务；调用方提供活跃连接时，与外层幂等和版本校验共享一次提交。"""
    if isinstance(db_path, sqlite3.Connection):
        if not db_path.in_transaction:
            raise ValueError("复用连接时须由调用方先开始事务")
        yield db_path
        return
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(path), timeout=15, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=15000")
        db.execute("BEGIN IMMEDIATE")
        _init_schema(db)
        yield db
        db.commit()
    except BaseException:
        if db.in_transaction:
            db.rollback()
        raise
    finally:
        db.close()


def _log_event(
    db: sqlite3.Connection,
    mission_id: str,
    actor: str,
    event_type: str,
    detail: dict,
    item_id: str | None = None,
) -> None:
    db.execute(
        "INSERT INTO events(mission_id, item_id, actor, event_type, detail_json, ts_ns) VALUES(?,?,?,?,?,?)",
        (mission_id, item_id, actor, event_type, json.dumps(detail, ensure_ascii=False), time.time_ns()),
    )


def _add_message(
    db: sqlite3.Connection,
    mission_id: str,
    kind: str,
    sender: str,
    recipient: str,
    content: str,
    item_id: str | None = None,
    meta: dict | None = None,
) -> str:
    msg_id = "msg-" + uuid.uuid4().hex[:12]
    db.execute(
        """INSERT INTO messages(msg_id, mission_id, item_id, kind, sender, recipient, content, meta_json, ts_ns)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        (
            msg_id,
            mission_id,
            item_id,
            kind,
            sender,
            recipient,
            content,
            json.dumps(meta or {}, ensure_ascii=False),
            time.time_ns(),
        ),
    )
    return msg_id


def _load_mission(db: sqlite3.Connection, mission_id: str) -> dict:
    row = db.execute("SELECT * FROM missions WHERE mission_id=?", (mission_id,)).fetchone()
    if not row:
        raise MeshError("MISSION_NOT_FOUND", f"找不到任务：{mission_id}")
    data = dict(row)
    data["user_allowed_members"] = json.loads(data["user_allowed_members"])
    data["allowed_members"] = json.loads(data["allowed_members"])
    data["roles"] = json.loads(data["roles_json"])
    data["allow_expand"] = bool(data["allow_expand"])
    data["upgrade_gate_state"] = data.get("upgrade_gate_state") or "NOT_APPLICABLE"
    data["upgrade_plan"] = json.loads(data.get("upgrade_plan_json") or "{}")
    data.pop("upgrade_plan_json", None)
    return data


def _release_item_leases(db: sqlite3.Connection, workspace: str, mission_id: str, item_id: str, epoch: int) -> None:
    db.execute(
        "DELETE FROM file_leases WHERE workspace=? AND mission_id=? AND item_id=? AND epoch=?",
        (workspace, mission_id, item_id, epoch),
    )


def create_mission(
    db_path: Path | str,
    mission_id: str,
    goal: str,
    workspace: str,
    entry_agent: str,
    allowed_members: list[str],
    controller: str | None = None,
    title: str | None = None,
    preset: str = "gemini_dsh_pair",
    allow_expand: bool = False,
    roles: dict[str, str] | None = None,
    heavy_gate_min_members: int = 3,
    heavy_gate_enabled: bool = True,
) -> tuple[str, dict]:
    """创建顶层协作任务单，永久保留用户指定的初始成员白名单。"""
    if not mission_id or not mission_id.strip():
        raise MeshError("INVALID_MISSION_ID", "mission_id 不能为空")
    if not goal or not goal.strip():
        raise MeshError("INVALID_GOAL", "任务目标不能为空")
    ws = str(Path(workspace).resolve())
    members = list(dict.fromkeys(m.strip().lower() for m in allowed_members if m and m.strip()))
    entry = entry_agent.strip().lower()
    ctrl = (controller or entry).strip().lower()
    if not members:
        raise MeshError("EMPTY_MEMBERS", "至少指定一名参与成员")
    if ctrl not in members:
        raise MeshError("CONTROLLER_NOT_IN_MEMBERS", f"主控 {ctrl} 必须在允许参与成员 {members} 之中")
    role_map = {k.strip().lower(): str(v) for k, v in (roles or {}).items() if k and k.strip()}
    now = time.time_ns()
    mid = mission_id.strip()

    with transaction(db_path) as db:
        existing = db.execute("SELECT * FROM missions WHERE mission_id=?", (mid,)).fetchone()
        if existing:
            same = (
                existing["goal"] == goal.strip()
                and existing["workspace"] == ws
                and existing["entry_agent"] == entry
                and existing["controller"] == ctrl
                and existing["preset"] == preset
                and bool(existing["allow_expand"]) == bool(allow_expand)
                and json.loads(existing["user_allowed_members"]) == members
                and json.loads(existing["roles_json"]) == role_map
            )
            if same:
                return "EXISTS", _load_mission(db, mid)
            raise MeshError("ORDER_CONFLICT", f"任务 {mid} 已存在但规格不一致")
        members_json = json.dumps(members, ensure_ascii=False)
        init_gate_state = (
            "TRIAGE_REQUIRED"
            if (heavy_gate_enabled and len(members) >= heavy_gate_min_members)
            else "NOT_APPLICABLE"
        )
        db.execute(
            """INSERT INTO missions(
                   mission_id, title, goal, workspace, preset, entry_agent, controller,
                   controller_epoch, user_allowed_members, allowed_members, allow_expand,
                   roles_json, upgrade_gate_state, upgrade_plan_json, state, version, created_ns, updated_ns
               ) VALUES(?,?,?,?,?,?,?,1,?,?,?,?,?,'{}','ACTIVE',1,?,?)""",
            (
                mid,
                (title or goal.strip()[:60]).strip(),
                goal.strip(),
                ws,
                preset,
                entry,
                ctrl,
                members_json,
                members_json,
                1 if allow_expand else 0,
                json.dumps(role_map, ensure_ascii=False),
                init_gate_state,
                now,
                now,
            ),
        )
        _log_event(
            db,
            mid,
            entry,
            "MISSION_CREATED",
            {
                "controller": ctrl,
                "user_allowed_members": members,
                "allow_expand": allow_expand,
                "preset": preset,
            },
        )
        if ctrl != entry:
            _add_message(
                db,
                mid,
                "handoff",
                entry,
                ctrl,
                f"用户指定由 {ctrl} 担任初始主控（入口：{entry}）",
                meta={"initial_handoff": True, "controller_epoch": 1},
            )
        return "CREATED", _load_mission(db, mid)


def transfer_controller(
    db_path: Path | str,
    mission_id: str,
    from_agent: str,
    to_agent: str,
    reason: str = "",
) -> dict:
    """动态转移主控权：CAS 原子更新并递增 controller_epoch，隔离旧主控在途回执。"""
    src = from_agent.strip().lower()
    dst = to_agent.strip().lower()
    if not src or not dst or src == dst:
        raise MeshError("INVALID_HANDOFF", "原主控与目标主控必须非空且不同")
    with transaction(db_path) as db:
        m = _load_mission(db, mission_id)
        if m["state"] != "ACTIVE":
            raise MeshError("MISSION_NOT_ACTIVE", f"任务状态为 {m['state']}，无法转移主控权")
        if m["controller"] != src:
            raise MeshError("NOT_CONTROLLER", f"当前主控为 {m['controller']}，{src} 无权移交")
        if dst not in m["allowed_members"]:
            raise MeshError(
                "MEMBER_NOT_ALLOWED",
                f"{dst} 不在任务允许参与范围 {m['allowed_members']} 内，拒绝转移主控权",
            )
        new_ctrl_epoch = m["controller_epoch"] + 1
        now = time.time_ns()
        cur = db.execute(
            """UPDATE missions
               SET controller=?, controller_epoch=?, version=version+1, updated_ns=?
               WHERE mission_id=? AND controller=? AND version=? AND state='ACTIVE'""",
            (dst, new_ctrl_epoch, now, mission_id, src, m["version"]),
        )
        if cur.rowcount != 1:
            raise MeshError("CONCURRENT_MODIFICATION", "主控权并发更新冲突，请重试")
        # 取消旧主控尚未认领的 QUEUED 队列（在途 RUNNING 项将在 admit/fail 时因 controller_epoch 不匹配而被隔离）
        db.execute(
            "UPDATE work_items SET state='CANCELLED', error_reason='CONTROLLER_CHANGED', updated_ns=? WHERE mission_id=? AND controller_epoch<? AND state='QUEUED'",
            (now, mission_id, new_ctrl_epoch),
        )
        msg_id = _add_message(
            db,
            mission_id,
            "handoff",
            src,
            dst,
            reason.strip() or f"{src} 将主控权转移给 {dst}",
            meta={"from": src, "to": dst, "controller_epoch": new_ctrl_epoch},
        )
        _log_event(
            db,
            mission_id,
            src,
            "CONTROLLER_HANDOFF",
            {"from": src, "to": dst, "controller_epoch": new_ctrl_epoch, "reason": reason, "msg_id": msg_id},
        )
        return _load_mission(db, mission_id)


def expand_team(
    db_path: Path | str,
    mission_id: str,
    by_agent: str,
    new_member: str,
    role_desc: str = "",
    reason: str = "",
    enabled_members: set[str] | None = None,
    heavy_gate_min_members: int = 3,
    heavy_gate_enabled: bool = True,
) -> dict:
    """仅当 allow_expand=True 时动态扩编，不修改 user_allowed_members 原始审计基准。"""
    actor = by_agent.strip().lower()
    member = new_member.strip().lower()
    if not member:
        raise MeshError("INVALID_MEMBER", "扩编成员名不能为空")
    if enabled_members is not None and member not in enabled_members:
        raise MeshError("MEMBER_DISABLED_OR_UNKNOWN", f"成员 {member} 未启用或未注册，拒绝扩编")
    with transaction(db_path) as db:
        m = _load_mission(db, mission_id)
        if m["state"] != "ACTIVE":
            raise MeshError("MISSION_NOT_ACTIVE", f"任务状态为 {m['state']}，无法扩编")
        if m["controller"] != actor:
            raise MeshError("NOT_CONTROLLER", f"仅当前主控 {m['controller']} 可发起扩编")
        if not m["allow_expand"]:
            raise MeshError("EXPAND_FORBIDDEN", "该任务锁定了用户指定的成员范围，禁止扩编")
        if member in m["allowed_members"]:
            return m
        updated_members = [*m["allowed_members"], member]
        updated_roles = dict(m["roles"])
        if role_desc.strip():
            updated_roles[member] = role_desc.strip()
        next_gate_state = m["upgrade_gate_state"]
        if (
            heavy_gate_enabled
            and len(updated_members) >= heavy_gate_min_members
        ):
            next_gate_state = "TRIAGE_REQUIRED"
        cur = db.execute(
            """UPDATE missions
               SET allowed_members=?, roles_json=?, upgrade_gate_state=?, upgrade_plan_json='{}',
                   version=version+1, updated_ns=?
               WHERE mission_id=? AND version=? AND state='ACTIVE'""",
            (
                json.dumps(updated_members, ensure_ascii=False),
                json.dumps(updated_roles, ensure_ascii=False),
                next_gate_state,
                time.time_ns(),
                mission_id,
                m["version"],
            ),
        )
        if cur.rowcount != 1:
            raise MeshError("CONCURRENT_MODIFICATION", "扩编并发更新冲突")
        _add_message(
            db,
            mission_id,
            "expand",
            actor,
            member,
            reason.strip() or f"主控 {actor} 动态引入成员 {member}",
            meta={"role": role_desc},
        )
        _log_event(db, mission_id, actor, "TEAM_EXPANDED", {"member": member, "role": role_desc, "reason": reason})
        return _load_mission(db, mission_id)


def _gate_error(mission: dict) -> str | None:
    return {"TRIAGE_REQUIRED": "TRIAGE_REQUIRED",
            "PENDING_USER_APPROVAL": "UPGRADE_APPROVAL_REQUIRED"}.get(mission.get("upgrade_gate_state"))


def _completion_check(db: sqlite3.Connection, mission: dict) -> dict:
    """同一事务中计算可完结性。历史返工项由同事务创建的后继项负责阻塞。"""
    mid = mission["mission_id"]
    items = db.execute(
        "SELECT item_id, executor, state FROM work_items WHERE mission_id=? ORDER BY created_ns, item_id",
        (mid,),
    ).fetchall()
    # 旧版会在移交主控时取消未执行的队列；取消项不冒充已验收结果。
    terminal = {"ACCEPTED", "REWORK_REQUESTED", "CANCELLED"}
    blockers = [dict(x) for x in items if x["state"] not in terminal]
    running = [dict(x) for x in db.execute(
        "SELECT call_id, kind, executor FROM mesh_calls WHERE mission_id=? AND state='RUNNING' ORDER BY started_ns",
        (mid,),
    )]
    leases = [r[0] for r in db.execute(
        "SELECT DISTINCT item_id FROM file_leases WHERE mission_id=? ORDER BY item_id", (mid,)
    )]
    gate = _gate_error(mission)
    unresolved = bool(blockers or running or leases or gate)
    return {
        "mission_id": mid,
        "can_complete": mission["state"] == "ACTIVE" and not unresolved,
        "inconsistent_completion": mission["state"] == "COMPLETED" and unresolved,
        "blocking_items": blockers,
        "running_calls": running,
        "lease_items": leases,
        "gate_error": gate,
        "cancelled_count": sum(x["state"] == "CANCELLED" for x in items),
    }


@contextmanager
def track_call(db_path, mission: dict | None, kind: str, target: str):
    """与 complete 串行登记，模型执行与消息落库期间不持有数据库写锁。"""
    cid = uuid.uuid4().hex
    mid = mission["mission_id"] if mission else None
    with transaction(db_path) as db:
        if mid:
            current = _load_mission(db, mid)
            if current["state"] != "ACTIVE":
                raise MeshError("MISSION_NOT_ACTIVE", "任务已关闭或暂停")
            if current["version"] != mission["version"]:
                raise MeshError("CONCURRENT_MODIFICATION", "派发前任务已变化，请重新确认")
            if target not in current["allowed_members"]:
                raise MeshError("MEMBER_NOT_ALLOWED", "目标不在允许范围")
            gate = _gate_error(current)
            if gate and kind != "triage":
                raise MeshError(gate, "评估或审批尚未完成")
        db.execute(
            "INSERT INTO mesh_calls(call_id,mission_id,kind,executor,state,started_ns) VALUES(?,?,?,?,'RUNNING',?)",
            (cid, mid, kind, target, time.time_ns()),
        )
    call = {"call_id": cid}
    state = "FAILED"
    try:
        yield call
        res = call.get("result")
        if res is not None and res.ok and not res.outside_files:
            state = "DONE"
    finally:
        res = call.get("result")
        usage = getattr(res, "usage", None)
        with transaction(db_path) as db:
            db.execute(
                """UPDATE mesh_calls SET state=?, elapsed=?, usage_json=?
                   WHERE call_id=? AND state='RUNNING'""",
                (state, getattr(res, "elapsed", None), json.dumps(usage) if usage is not None else None, cid),
            )


def set_mission_state(db_path: Path | str, mission_id: str, by_agent: str, new_state: str, reason: str = "") -> dict:
    """暂停、恢复、取消或完结任务。"""
    if new_state not in MISSION_STATES:
        raise MeshError("INVALID_STATE", f"无效任务状态：{new_state}")
    actor = by_agent.strip().lower()
    with transaction(db_path) as db:
        m = _load_mission(db, mission_id)
        if actor != "user" and actor != m["controller"]:
            raise MeshError("NOT_CONTROLLER", f"仅 user 或主控 {m['controller']} 可变更任务状态")
        allowed_transitions = {
            "ACTIVE": ("PAUSED", "COMPLETED", "CANCELLED"),
            "PAUSED": ("ACTIVE", "CANCELLED"),
            "COMPLETED": (),
            "CANCELLED": (),
        }
        if new_state not in allowed_transitions[m["state"]]:
            raise MeshError("INVALID_TRANSITION", f"不允许从 {m['state']} 迁移到 {new_state}")
        if new_state == "COMPLETED":
            check = _completion_check(db, m)
            if not check["can_complete"]:
                raise MeshError(
                    "COMPLETION_BLOCKED",
                    "尚有未结束或未验收的工作、文件租约或待办审批。请先查看 status；放弃任务请使用 cancel。",
                    detail=check,
                )
        now = time.time_ns()
        cur = db.execute(
            "UPDATE missions SET state=?, version=version+1, updated_ns=? WHERE mission_id=? AND version=?",
            (new_state, now, mission_id, m["version"]),
        )
        if cur.rowcount != 1:
            raise MeshError("CONCURRENT_MODIFICATION", "任务状态更新冲突")
        if new_state == "CANCELLED":
            db.execute(
                "UPDATE work_items SET state='CANCELLED', updated_ns=? WHERE mission_id=? AND state='QUEUED'",
                (now, mission_id),
            )
            # 仅释放非 RUNNING 项的残留锁；仍在 RUNNING 的子任务保留锁直至完成或 reconcile
            db.execute(
                """DELETE FROM file_leases
                   WHERE workspace=? AND mission_id=?
                     AND item_id NOT IN (SELECT item_id FROM work_items WHERE mission_id=? AND state='RUNNING')""",
                (m["workspace"], mission_id, mission_id),
            )
        _log_event(db, mission_id, actor, f"MISSION_{new_state}", {"from": m["state"], "reason": reason})
        return _load_mission(db, mission_id)


def create_work_batch(db_path, orders: list[dict], expected_version: int) -> list[dict]:
    """所有子任务的校验和入队必须一起提交，避免批次失败后遗留半批任务。"""
    created = []
    with transaction(db_path) as db:
        for order in orders:
            if _load_mission(db, order["mission_id"])["version"] != expected_version:
                raise MeshError("CONCURRENT_MODIFICATION", "派单前成员或方案已改变，请重新核对")
            _, item = create_work_item(db_path, **order, _db=db)
            created.append(item)
    return created


def create_work_item(
    db_path: Path | str,
    mission_id: str,
    assigned_by: str,
    executor: str,
    brief: str,
    mode: str = "read-only",
    allow_paths: list[str] | None = None,
    round_no: int | None = None,
    item_id: str | None = None,
    role_desc: str = "",
    model: str | None = None,
    effort: str | None = None,
    depends_on: list[str] | None = None,
    rework_count: int = 0,
    call_chain: list[str] | None = None,
    max_call_depth: int = 2,
    *, _db: sqlite3.Connection | None = None,
) -> tuple[str, dict]:
    """创建可追踪子任务（校验主控权限、成员白名单、调用链深度、路径规范与防重）。"""
    assigner = assigned_by.strip().lower()
    target = executor.strip().lower()
    if mode not in MODES:
        raise MeshError("INVALID_MODE", f"无效执行模式：{mode}")
    if type(brief) is not str or not brief.strip() or len(brief) > 12000:
        raise MeshError("INVALID_BRIEF", "任务说明为空或超过 12000 字符")
    norm_paths = sorted(set(normalize_rel_path(p) for p in (allow_paths or [])))
    if mode == "edit" and not norm_paths:
        raise MeshError("ALLOW_PATHS_REQUIRED", "edit 模式必须明确指定 --allow 相对路径")
    if mode == "read-only" and norm_paths:
        raise MeshError("ALLOW_PATHS_FORBIDDEN", "read-only 模式不允许指定 --allow 可写路径")
    deps = list(dict.fromkeys(d.strip() for d in (depends_on or []) if d and d.strip()))
    chain = [c.strip().lower() for c in (call_chain or [assigner, target]) if c and c.strip()]
    depth = max(0, len(chain) - 1)
    if depth > max_call_depth:
        raise MeshError("MAX_DEPTH_EXCEEDED", f"调用链 {chain} 深度 {depth} 超过上限 {max_call_depth}")

    brief_text = brief.strip()
    brief_hash = hashlib.sha256(brief_text.encode("utf-8")).hexdigest()[:16]

    with (transaction(db_path) if _db is None else nullcontext(_db)) as db:
        m = _load_mission(db, mission_id)
        if m["state"] != "ACTIVE":
            raise MeshError("MISSION_NOT_ACTIVE", f"任务状态为 {m['state']}，禁止派单")
        if problem := _gate_error(m):
            raise MeshError(problem, "成员方案尚未评估或审批")
        if mode != "read-only" and m["preset"] == "review_only":
            raise MeshError("READ_ONLY_PRESET", "只读复核任务禁止派发编辑")
        if assigner != m["controller"]:
            raise MeshError("NOT_CONTROLLER", f"当前主控为 {m['controller']}，{assigner} 无权派单")
        if target not in m["allowed_members"]:
            raise MeshError(
                "MEMBER_NOT_ALLOWED",
                f"成员 {target} 不在允许参与范围 {m['allowed_members']} 中",
            )
        for dep in deps:
            dep_row = db.execute("SELECT mission_id FROM work_items WHERE item_id=?", (dep,)).fetchone()
            if not dep_row or dep_row["mission_id"] != mission_id:
                raise MeshError("INVALID_DEPENDENCY", f"依赖子任务不存在或不属于本任务：{dep}")

        if round_no is None:
            last_round = db.execute(
                "SELECT COALESCE(MAX(round_no), 0) FROM work_items WHERE mission_id=? AND executor=?",
                (mission_id, target),
            ).fetchone()[0]
            round_no = last_round + 1
        elif type(round_no) is not int or round_no < 1:
            raise MeshError("INVALID_ROUND", "round_no 必须为正整数")

        dup = db.execute(
            "SELECT * FROM work_items WHERE mission_id=? AND round_no=? AND executor=?",
            (mission_id, round_no, target),
        ).fetchone()
        if dup:
            if (dup["brief_hash"] == brief_hash and dup["mode"] == mode
                    and json.loads(dup["allow_paths"]) == norm_paths
                    and json.loads(dup["depends_on"]) == deps and dup["model"] == model
                    and dup["effort"] == effort and dup["controller_epoch"] == m["controller_epoch"]):
                return "EXISTS", _row_to_item(dup)
            raise MeshError(
                "ORDER_CONFLICT",
                f"任务 {mission_id} 第 {round_no} 轮已存在 {target} 的不同子任务（{dup['item_id']}）",
            )

        wid = item_id.strip() if item_id and item_id.strip() else f"{mission_id}-R{round_no}-{target}-{uuid.uuid4().hex[:6]}"
        now = time.time_ns()
        db.execute(
            """INSERT INTO work_items(
                   item_id, mission_id, round_no, rework_count, controller_epoch, executor, assigned_by, mode,
                   role_desc, brief, brief_hash, allow_paths, model, effort, depends_on,
                   call_chain, call_depth, epoch, state, created_ns, updated_ns
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,'QUEUED',?,?)""",
            (
                wid,
                mission_id,
                round_no,
                rework_count,
                m["controller_epoch"],
                target,
                assigner,
                mode,
                role_desc or m["roles"].get(target, ""),
                brief_text,
                brief_hash,
                json.dumps(norm_paths, ensure_ascii=False),
                model,
                effort,
                json.dumps(deps, ensure_ascii=False),
                json.dumps(chain, ensure_ascii=False),
                depth,
                now,
                now,
            ),
        )
        _add_message(
            db,
            mission_id,
            "delegate",
            assigner,
            target,
            brief_text,
            item_id=wid,
            meta={
                "round_no": round_no,
                "mode": mode,
                "allow_paths": norm_paths,
                "model": model,
                "effort": effort,
                "controller_epoch": m["controller_epoch"],
                "call_chain": chain,
            },
        )
        _log_event(
            db,
            mission_id,
            assigner,
            "ITEM_QUEUED",
            {"executor": target, "round_no": round_no, "mode": mode, "allow_paths": norm_paths, "call_chain": chain},
            item_id=wid,
        )
        row = db.execute("SELECT * FROM work_items WHERE item_id=?", (wid,)).fetchone()
        return "CREATED", _row_to_item(row)


def claim_work_item(
    db_path: Path | str,
    item_id: str,
    pid: int | None = None,
    lease_ttl_seconds: int = 300,
) -> tuple[bool, int | str, dict | None]:
    """原子认领子任务并获取文件级互斥锁。绝不误删仍在 RUNNING 任务的过期锁以防双写。"""
    now = time.time_ns()
    expires = now + lease_ttl_seconds * 10**9
    with transaction(db_path) as db:
        row = db.execute("SELECT * FROM work_items WHERE item_id=?", (item_id,)).fetchone()
        if not row:
            return False, "ITEM_NOT_FOUND", None
        m = _load_mission(db, row["mission_id"])
        if m["state"] != "ACTIVE":
            return False, "MISSION_NOT_ACTIVE", {"mission_state": m["state"]}
        if row["controller_epoch"] != m["controller_epoch"]:
            return False, "CONTROLLER_CHANGED", {"item_epoch": row["controller_epoch"], "mission_epoch": m["controller_epoch"]}
        if problem := _gate_error(m):
            return False, problem, None
        if row["mode"] != "read-only" and m["preset"] == "review_only":
            return False, "READ_ONLY_PRESET", None
        if row["state"] != "QUEUED":
            return False, f"NOT_QUEUED:{row['state']}", None

        deps = json.loads(row["depends_on"])
        for dep in deps:
            dep_state = db.execute("SELECT state FROM work_items WHERE item_id=?", (dep,)).fetchone()
            if not dep_state or dep_state["state"] not in ("READY_FOR_REVIEW", "ACCEPTED"):
                return (
                    False,
                    "DEPENDENCY_NOT_READY",
                    {"dependency": dep, "state": dep_state["state"] if dep_state else None},
                )

        allow_paths = json.loads(row["allow_paths"])
        if row["mode"] == "edit":
            # 仅清理对应子任务已非 RUNNING 的残留锁；仍在 RUNNING 的超时锁严禁强删，必须人工/主控 reconcile
            db.execute(
                """DELETE FROM file_leases
                   WHERE workspace=?
                     AND item_id NOT IN (SELECT item_id FROM work_items WHERE state='RUNNING')""",
                (m["workspace"],),
            )
            existing_leases = db.execute(
                """SELECT l.rel_path, l.item_id, l.holder, l.epoch, l.expires_ns, w.state AS item_state
                   FROM file_leases l
                   LEFT JOIN work_items w ON w.item_id = l.item_id
                   WHERE l.workspace=?""",
                (m["workspace"],),
            ).fetchall()
            for req_path in allow_paths:
                for lease in existing_leases:
                    if lease["item_id"] != item_id and paths_conflict(req_path, lease["rel_path"]):
                        code = "FILE_LOCK_STALE_RUNNING" if lease["expires_ns"] <= now else "FILE_LOCK_CONFLICT"
                        return (
                            False,
                            code,
                            {
                                "requested": req_path,
                                "locked_path": lease["rel_path"],
                                "holder": lease["holder"],
                                "holder_item_id": lease["item_id"],
                                "holder_state": lease["item_state"],
                            },
                        )

        new_epoch = row["epoch"] + 1
        cur = db.execute(
            """UPDATE work_items
               SET state='RUNNING', epoch=?, pid=?, updated_ns=?
               WHERE item_id=? AND state='QUEUED' AND epoch=?""",
            (new_epoch, pid, now, item_id, row["epoch"]),
        )
        if cur.rowcount != 1:
            return False, "CLAIM_RACE_LOST", None

        if row["mode"] == "edit":
            for req_path in allow_paths:
                db.execute(
                    """INSERT INTO file_leases(workspace, rel_path, mission_id, item_id, holder, epoch, acquired_ns, expires_ns)
                       VALUES(?,?,?,?,?,?,?,?)""",
                    (m["workspace"], req_path, m["mission_id"], item_id, row["executor"], new_epoch, now, expires),
                )

        _log_event(
            db,
            m["mission_id"],
            row["executor"],
            "ITEM_RUNNING",
            {"epoch": new_epoch, "pid": pid, "locked_paths": allow_paths},
            item_id=item_id,
        )
        return True, new_epoch, None


def admit_receipt(
    db_path: Path | str,
    item_id: str,
    expected_epoch: int,
    receipt_raw: str,
    changed_files: list[str] | None = None,
    outside_files: list[str] | None = None,
    changed_hashes: dict[str, str] | None = None,
    job_id: str = "",
    elapsed: float | None = None,
    usage: dict | None = None,
) -> str:
    """严格校验回执与主控代次，通过 CAS 写入 READY_FOR_REVIEW，异常/失败分支均安全释放锁。"""
    if type(receipt_raw) is not str:
        return "TYPE_INVALID"
    try:
        parsed = parse_strict_json(receipt_raw)
    except (ValueError, RecursionError):
        return "INVALID_JSON"

    changed = sorted(set(changed_files or []))
    outside = sorted(set(outside_files or []))

    with transaction(db_path) as db:
        row = db.execute("SELECT * FROM work_items WHERE item_id=?", (item_id,)).fetchone()
        if not row:
            return "ITEM_NOT_FOUND"
        m = _load_mission(db, row["mission_id"])
        if row["epoch"] != expected_epoch:
            return "EPOCH_MISMATCH"
        if row["state"] in (REVIEW, "ACCEPTED"):
            return "DUPLICATE"
        if row["state"] != "RUNNING":
            return "NOT_RUNNING"
        if m["state"] == "CANCELLED":
            db.execute(
                """UPDATE work_items SET state='CANCELLED', error_reason='MISSION_CANCELLED', updated_ns=?,
                   changed_files=?, outside_files=?, job_id=?, elapsed=?, usage_json=?
                   WHERE item_id=? AND epoch=? AND state='RUNNING'""",
                (time.time_ns(), json.dumps(changed), json.dumps(outside), job_id, elapsed,
                 json.dumps(usage or {}), item_id, expected_epoch),
            )
            _release_item_leases(db, m["workspace"], row["mission_id"], item_id, expected_epoch)
            _log_event(db, row["mission_id"], row["executor"], "CANCELLED_RECEIPT", {}, item_id=item_id)
            return "MISSION_CANCELLED"
        if row["controller_epoch"] != m["controller_epoch"]:
            now = time.time_ns()
            db.execute(
                """UPDATE work_items
                   SET state='CHECK_REQUIRED', error_reason='CONTROLLER_CHANGED', changed_files=?, outside_files=?,
                       job_id=?, elapsed=?, usage_json=?, updated_ns=?
                   WHERE item_id=? AND epoch=? AND state='RUNNING'""",
                (
                    json.dumps(changed, ensure_ascii=False),
                    json.dumps(outside, ensure_ascii=False),
                    job_id,
                    elapsed,
                    json.dumps(usage or {}, ensure_ascii=False),
                    now,
                    item_id,
                    expected_epoch,
                ),
            )
            _release_item_leases(db, m["workspace"], row["mission_id"], item_id, expected_epoch)
            _log_event(
                db,
                row["mission_id"],
                row["executor"],
                "STALE_CONTROLLER_BLOCKED",
                {"item_controller_epoch": row["controller_epoch"], "mission_controller_epoch": m["controller_epoch"]},
                item_id=item_id,
            )
            return "CONTROLLER_CHANGED"

        if outside:
            now = time.time_ns()
            db.execute(
                """UPDATE work_items
                   SET state='CHECK_REQUIRED', changed_files=?, outside_files=?, error_reason='OUTSIDE_FILES_CHANGED',
                       job_id=?, elapsed=?, usage_json=?, updated_ns=?
                   WHERE item_id=? AND epoch=? AND state='RUNNING'""",
                (
                    json.dumps(changed, ensure_ascii=False),
                    json.dumps(outside, ensure_ascii=False),
                    job_id,
                    elapsed,
                    json.dumps(usage or {}, ensure_ascii=False),
                    now,
                    item_id,
                    expected_epoch,
                ),
            )
            _release_item_leases(db, m["workspace"], row["mission_id"], item_id, expected_epoch)
            _log_event(
                db,
                row["mission_id"],
                row["executor"],
                "OUTSIDE_FILES_BLOCKED",
                {"epoch": expected_epoch, "changed": changed, "outside": outside},
                item_id=item_id,
            )
            return "OUTSIDE_FILES_CHANGED"

        expected = ExpectedReceipt(
            mission_id=row["mission_id"],
            item_id=row["item_id"],
            round_no=row["round_no"],
            epoch=expected_epoch,
            executor=row["executor"],
        )
        verdict = check_receipt(expected, parsed)
        if verdict != REVIEW:
            # 校验未通过时，保持 RUNNING 让调用方显式转 fail_work_item（释放锁），避免静默丢状态
            return verdict

        now = time.time_ns()
        hashes_json = json.dumps(changed_hashes or {}, ensure_ascii=False)
        cur = db.execute(
            """UPDATE work_items
               SET state=?, receipt_json=?, evidence=?, changed_files=?, outside_files='[]',
                   changed_hashes=?, error_reason=NULL, job_id=?, elapsed=?, usage_json=?, updated_ns=?
               WHERE item_id=? AND epoch=? AND state='RUNNING'""",
            (
                REVIEW,
                receipt_raw,
                parsed["evidence"],
                json.dumps(changed, ensure_ascii=False),
                hashes_json,
                job_id,
                elapsed,
                json.dumps(usage or {}, ensure_ascii=False),
                now,
                item_id,
                expected_epoch,
            ),
        )
        if cur.rowcount != 1:
            return "CONCURRENT_STATE_CHANGED"

        _release_item_leases(db, m["workspace"], row["mission_id"], item_id, expected_epoch)
        _add_message(
            db,
            row["mission_id"],
            "receipt",
            row["executor"],
            row["assigned_by"],
            parsed["evidence"],
            item_id=item_id,
            meta={"round_no": row["round_no"], "epoch": expected_epoch, "changed_files": changed, "job_id": job_id},
        )
        _log_event(
            db,
            row["mission_id"],
            row["executor"],
            REVIEW,
            {"epoch": expected_epoch, "job_id": job_id, "elapsed": elapsed, "changed_files": changed},
            item_id=item_id,
        )
        return REVIEW


def fail_work_item(
    db_path: Path | str,
    item_id: str,
    expected_epoch: int,
    reason: str,
    changed_files: list[str] | None = None,
    outside_files: list[str] | None = None,
    job_id: str = "",
    elapsed: float | None = None,
    usage: dict | None = None,
) -> str:
    """将运行中任务标记为 CHECK_REQUIRED 并精准释放其文件锁（不自动重发）。"""
    with transaction(db_path) as db:
        row = db.execute("SELECT * FROM work_items WHERE item_id=?", (item_id,)).fetchone()
        if not row:
            return "ITEM_NOT_FOUND"
        m = _load_mission(db, row["mission_id"])
        if row["epoch"] != expected_epoch:
            return "EPOCH_MISMATCH"
        state = "CANCELLED" if m["state"] == "CANCELLED" else "CHECK_REQUIRED"
        cur = db.execute(
            """UPDATE work_items
               SET state=?, error_reason=?, changed_files=?, outside_files=?,
                   job_id=?, elapsed=?, usage_json=?, updated_ns=?
               WHERE item_id=? AND epoch=? AND state='RUNNING'""",
            (
                state, str(reason)[:500],
                json.dumps(sorted(set(changed_files or [])), ensure_ascii=False),
                json.dumps(sorted(set(outside_files or [])), ensure_ascii=False),
                job_id,
                elapsed,
                json.dumps(usage or {}, ensure_ascii=False),
                time.time_ns(),
                item_id,
                expected_epoch,
            ),
        )
        if cur.rowcount != 1:
            return "NOT_RUNNING"
        _release_item_leases(db, m["workspace"], row["mission_id"], item_id, expected_epoch)
        _log_event(
            db,
            row["mission_id"],
            row["executor"],
            state,
            {"epoch": expected_epoch, "reason": str(reason)[:500], "outside_files": outside_files or []},
            item_id=item_id,
        )
        return state


def review_work_item(
    db_path: Path | str,
    mission_id: str,
    item_id: str,
    by_agent: str,
    decision: str,
    note: str = "",
    rework_brief: str | None = None,
    max_rework: int = 2,
) -> dict:
    """主控显式验收或打回返工（校验 ACTIVE、controller_epoch、续增 epoch 并重指下游依赖）。"""
    reviewer = by_agent.strip().lower()
    if decision not in ("accept", "rework"):
        raise MeshError("INVALID_DECISION", "decision 必须为 accept 或 rework")
    with transaction(db_path) as db:
        m = _load_mission(db, mission_id)
        if m["state"] != "ACTIVE":
            raise MeshError("MISSION_NOT_ACTIVE", f"任务状态为 {m['state']}，禁止验收或返工")
        if reviewer != m["controller"] and reviewer != "user":
            raise MeshError("NOT_CONTROLLER", f"当前主控为 {m['controller']}，{reviewer} 无权验收")
        row = db.execute("SELECT * FROM work_items WHERE item_id=? AND mission_id=?", (item_id, mission_id)).fetchone()
        if not row:
            raise MeshError("ITEM_NOT_FOUND", f"找不到子任务：{item_id}")
        if reviewer != "user" and row["controller_epoch"] != m["controller_epoch"]:
            raise MeshError("CONTROLLER_CHANGED", "该子任务属于历史主控代次，请由新主控重新派单或由 user 裁定")

        now = time.time_ns()
        if decision == "accept":
            if row["state"] != REVIEW:
                raise MeshError("NOT_READY_FOR_REVIEW", f"子任务当前状态为 {row['state']}，不能直接验收")
            cur = db.execute(
                """UPDATE work_items
                   SET state='ACCEPTED', review_note=?, reviewed_by=?, updated_ns=?
                   WHERE item_id=? AND state=?""",
                (note.strip(), reviewer, now, item_id, REVIEW),
            )
            if cur.rowcount != 1:
                raise MeshError("CONCURRENT_MODIFICATION", "验收并发冲突")
            _add_message(
                db, mission_id, "review", reviewer, row["executor"], note.strip() or "验收通过", item_id=item_id, meta={"decision": "accept"}
            )
            _log_event(db, mission_id, reviewer, "ITEM_ACCEPTED", {"note": note.strip()}, item_id=item_id)
            updated = db.execute("SELECT * FROM work_items WHERE item_id=?", (item_id,)).fetchone()
            return {"decision": "accept", "item": _row_to_item(updated)}

        # rework
        if row["state"] not in (REVIEW, "CHECK_REQUIRED"):
            raise MeshError("CANNOT_REWORK", f"当前状态 {row['state']} 不支持打回返工")
        if row["rework_count"] >= max_rework:
            raise MeshError("MAX_REWORK_EXCEEDED", f"已达最大返工次数上限（{max_rework}），请人工介入")
        next_brief = (rework_brief or f"{row['brief']}\n\n【返工要求】{note.strip()}").strip()
        cur = db.execute(
            """UPDATE work_items
               SET state='REWORK_REQUESTED', review_note=?, reviewed_by=?, updated_ns=?
               WHERE item_id=? AND state IN (?, 'CHECK_REQUIRED')""",
            (note.strip(), reviewer, now, item_id, REVIEW),
        )
        if cur.rowcount != 1:
            raise MeshError("CONCURRENT_MODIFICATION", "返工并发冲突")

        next_round = db.execute(
            "SELECT COALESCE(MAX(round_no), 0) + 1 FROM work_items WHERE mission_id=? AND executor=?",
            (mission_id, row["executor"]),
        ).fetchone()[0]
        new_id = f"{mission_id}-R{next_round}-{row['executor']}-{uuid.uuid4().hex[:6]}"
        brief_hash = hashlib.sha256(next_brief.encode("utf-8")).hexdigest()[:16]
        # epoch 从旧任务续增而非归零，彻底避免新旧回执 epoch 碰撞
        base_epoch = max(row["epoch"], 0)
        db.execute(
            """INSERT INTO work_items(
                   item_id, mission_id, round_no, rework_count, controller_epoch, executor, assigned_by, mode,
                   role_desc, brief, brief_hash, allow_paths, model, effort, depends_on,
                   call_chain, call_depth, epoch, state, created_ns, updated_ns
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'QUEUED',?,?)""",
            (
                new_id,
                mission_id,
                next_round,
                row["rework_count"] + 1,
                m["controller_epoch"],
                row["executor"],
                reviewer,
                row["mode"],
                row["role_desc"],
                next_brief,
                brief_hash,
                row["allow_paths"],
                row["model"],
                row["effort"],
                row["depends_on"],
                row["call_chain"],
                row["call_depth"],
                base_epoch,
                now,
                now,
            ),
        )
        # 自动将同任务下处于 QUEUED 且依赖旧 item_id 的下游任务重指到新返工项，防死锁
        rewired: list[str] = []
        queued_rows = db.execute(
            "SELECT item_id, depends_on FROM work_items WHERE mission_id=? AND state='QUEUED' AND item_id!=?",
            (mission_id, new_id),
        ).fetchall()
        for qr in queued_rows:
            deps = json.loads(qr["depends_on"])
            if item_id in deps:
                new_deps = [new_id if d == item_id else d for d in deps]
                db.execute(
                    "UPDATE work_items SET depends_on=?, updated_ns=? WHERE item_id=? AND state='QUEUED'",
                    (json.dumps(new_deps, ensure_ascii=False), now, qr["item_id"]),
                )
                rewired.append(qr["item_id"])

        _add_message(
            db,
            mission_id,
            "rework",
            reviewer,
            row["executor"],
            f"打回返工（第 {row['rework_count'] + 1} 次）：{note.strip()}",
            item_id=new_id,
            meta={"previous_item_id": item_id, "round_no": next_round, "rewired_dependents": rewired},
        )
        _log_event(
            db,
            mission_id,
            reviewer,
            "ITEM_REWORK_CREATED",
            {
                "previous_item_id": item_id,
                "new_item_id": new_id,
                "rework_count": row["rework_count"] + 1,
                "rewired_dependents": rewired,
            },
            item_id=new_id,
        )
        new_row = db.execute("SELECT * FROM work_items WHERE item_id=?", (new_id,)).fetchone()
        return {"decision": "rework", "previous_item_id": item_id, "new_item": _row_to_item(new_row), "rewired_dependents": rewired}


def record_consult(
    db_path: Path | str,
    mission_id: str,
    sender: str,
    recipient: str,
    question: str,
    answer: str | None = None,
    meta: dict | None = None,
) -> dict:
    """记录智能体间点对点咨询与答复（校验用户范围边界）。"""
    src = sender.strip().lower()
    dst = recipient.strip().lower()
    if src == dst:
        raise MeshError("SELF_CONSULT", "不能向自己发起咨询")
    with transaction(db_path) as db:
        m = _load_mission(db, mission_id)
        if m["state"] != "ACTIVE":
            raise MeshError("MISSION_NOT_ACTIVE", f"任务状态为 {m['state']}，禁止咨询")
        if src not in m["allowed_members"] or dst not in m["allowed_members"]:
            raise MeshError(
                "MEMBER_NOT_ALLOWED",
                f"咨询双方（{src} -> {dst}）均必须在允许成员 {m['allowed_members']} 内",
            )
        q_id = _add_message(db, mission_id, "consult", src, dst, question.strip(), meta=meta)
        r_id = None
        if answer is not None:
            r_id = _add_message(
                db,
                mission_id,
                "consult_reply",
                dst,
                src,
                answer.strip(),
                meta={**(meta or {}), "in_reply_to": q_id},
            )
        _log_event(db, mission_id, src, "CONSULT", {"to": dst, "question_msg_id": q_id, "reply_msg_id": r_id})
        return {"question_msg_id": q_id, "reply_msg_id": r_id}


def reconcile_stale(
    db_path: Path | str,
    mission_id: str | None = None,
    warn_seconds: int = 240,
    mark_check: bool = False,
    now_ns: int | None = None,
) -> list[dict]:
    """巡检超时或时钟异常的 RUNNING 子任务；默认仅告警，显式 mark_check=True 时转 CHECK_REQUIRED 并释放锁。"""
    instant = time.time_ns() if now_ns is None else now_ns
    stale: list[dict] = []
    with transaction(db_path) as db:
        rows = db.execute(
            """SELECT w.*, m.workspace AS mission_workspace
               FROM work_items w
               JOIN missions m ON m.mission_id = w.mission_id
               WHERE w.state='RUNNING' AND (? IS NULL OR w.mission_id=?)
               ORDER BY w.updated_ns ASC""",
            (mission_id, mission_id),
        ).fetchall()
        for row in rows:
            age_s = (instant - row["updated_ns"]) / 1e9
            if age_s >= warn_seconds or age_s < 0:
                reason = "CLOCK_SKEW_SUSPECTED" if age_s < 0 else f"RUNNING_EXCEEDED_{warn_seconds}S"
                item_info = {
                    "mission_id": row["mission_id"],
                    "item_id": row["item_id"],
                    "executor": row["executor"],
                    "epoch": row["epoch"],
                    "age_seconds": round(age_s, 2),
                    "reason": reason,
                    "marked_check_required": False,
                }
                if mark_check:
                    cur = db.execute(
                        """UPDATE work_items
                           SET state='CHECK_REQUIRED', error_reason=?, updated_ns=?
                           WHERE item_id=? AND epoch=? AND state='RUNNING'""",
                        (reason, instant, row["item_id"], row["epoch"]),
                    )
                    if cur.rowcount == 1:
                        _release_item_leases(db, row["mission_workspace"], row["mission_id"], row["item_id"], row["epoch"])
                        _log_event(
                            db,
                            row["mission_id"],
                            "system",
                            "STALE_MARKED_CHECK_REQUIRED",
                            {"epoch": row["epoch"], "reason": reason, "age_seconds": round(age_s, 2)},
                            item_id=row["item_id"],
                        )
                        item_info["marked_check_required"] = True
                stale.append(item_info)
        # 非派单调用同样可能因进程退出而失联。仅在显式 mark_check 时解除占用。
        calls = db.execute(
            "SELECT * FROM mesh_calls WHERE state='RUNNING' AND (? IS NULL OR mission_id=?)",
            (mission_id, mission_id),
        ).fetchall()
        for call in calls:
            age = (instant - call["started_ns"]) / 1e9
            if 0 <= age < warn_seconds:
                continue
            if mark_check:
                db.execute("UPDATE mesh_calls SET state='INTERRUPTED' WHERE call_id=? AND state='RUNNING'",
                           (call["call_id"],))
            stale.append({"mission_id": call["mission_id"], "call_id": call["call_id"],
                          "executor": call["executor"], "age_seconds": round(age, 2),
                          "reason": "STALE_AUX_CALL", "marked_interrupted": mark_check})
    return stale


def get_mission_status(
    db_path: Path | str,
    mission_id: str,
    include_messages: bool = False,
    include_events: bool = False,
) -> dict:
    """获取任务完整快照（含子任务、活跃文件锁及可选消息/事件流）。"""
    with transaction(db_path) as db:
        m = _load_mission(db, mission_id)
        items = [
            _row_to_item(r)
            for r in db.execute(
                "SELECT * FROM work_items WHERE mission_id=? ORDER BY created_ns ASC, round_no ASC",
                (mission_id,),
            ).fetchall()
        ]
        leases = [
            dict(r)
            for r in db.execute(
                "SELECT workspace, rel_path, item_id, holder, epoch, expires_ns FROM file_leases WHERE mission_id=?",
                (mission_id,),
            ).fetchall()
        ]
        result = {
            "mission": m,
            "items": items,
            "completion": _completion_check(db, m),
            "active_leases": leases,
            "summary": {
                "total": len(items),
                "cancelled": sum(1 for x in items if x["state"] == "CANCELLED"),
                "queued": sum(1 for x in items if x["state"] == "QUEUED"),
                "running": sum(1 for x in items if x["state"] == "RUNNING"),
                "ready_for_review": sum(1 for x in items if x["state"] == REVIEW),
                "accepted": sum(1 for x in items if x["state"] == "ACCEPTED"),
                "check_required": sum(1 for x in items if x["state"] == "CHECK_REQUIRED"),
                "rework_requested": sum(1 for x in items if x["state"] == "REWORK_REQUESTED"),
            },
        }
        if include_messages:
            result["messages"] = [
                {
                    **dict(r),
                    "meta": json.loads(r["meta_json"]),
                }
                for r in db.execute(
                    "SELECT msg_id, item_id, kind, sender, recipient, content, meta_json, ts_ns FROM messages WHERE mission_id=? ORDER BY ts_ns ASC",
                    (mission_id,),
                ).fetchall()
            ]
        if include_events:
            result["events"] = [
                {
                    **dict(r),
                    "detail": json.loads(r["detail_json"]),
                }
                for r in db.execute(
                    "SELECT seq, item_id, actor, event_type, detail_json, ts_ns FROM events WHERE mission_id=? ORDER BY seq ASC",
                    (mission_id,),
                ).fetchall()
            ]
        return result


def _usage_values(raw) -> dict:
    """兼容常用字段名；缺失、负数、布尔和损坏数据均不换算为零。"""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = {}
    raw = raw if isinstance(raw, dict) else {}

    def number(*fields):
        for field in fields:
            value = raw.get(field)
            if type(value) is int and value >= 0:
                return value
            if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 18:
                return int(value)
        return None

    inp = number("input_tokens", "inputTokens", "prompt_tokens", "promptTokenCount")
    out = number("output_tokens", "outputTokens", "completion_tokens", "candidatesTokenCount")
    cached = number("cached_input_tokens", "cache_read_tokens", "cacheReadTokens", "cachedContentTokenCount")
    total = number("total_tokens", "totalTokens", "totalTokenCount")
    if inp is not None and out is not None and (total is None or total == 0):
        total = inp + out
    return {"input_tokens": inp, "output_tokens": out, "cached_input_tokens": cached, "total_tokens": total}


def summarize_usage(db_path: Path | str) -> dict:
    """按真实执行汇总已知用量。旧版咨询只读问题侧，避免问题和回答重复计费。"""
    by_agent = {}

    def add(agent, kind, state, raw, elapsed):
        slot = by_agent.setdefault(agent, {
            "executor": agent, "runs": 0, "accepted": 0, "running": 0, "queued": 0,
            "elapsed_total": 0.0, "usage_known": 0, "usage_unknown": 0, "by_kind": {},
            "input_tokens": None, "output_tokens": None, "cached_input_tokens": None, "total_tokens": None,
        })
        if state in ("QUEUED", "RUNNING"):
            slot[state.lower()] += 1
            return
        slot["runs"] += 1
        slot["by_kind"][kind] = slot["by_kind"].get(kind, 0) + 1
        slot["accepted"] += int(state == "ACCEPTED")
        if type(elapsed) in (int, float) and 0 <= elapsed < float("inf"):
            slot["elapsed_total"] += elapsed
        counts = _usage_values(raw)
        slot["usage_unknown" if counts["total_tokens"] is None else "usage_known"] += 1
        for k, value in counts.items():
            if value is not None:
                slot[k] = (slot[k] or 0) + value

    with transaction(db_path) as db:
        for row in db.execute("SELECT executor, state, elapsed, usage_json, job_id, epoch FROM work_items"):
            if row["state"] == "CANCELLED" and not row["job_id"] and not row["usage_json"] and not row["epoch"]:
                continue
            add(row["executor"], "dispatch", row["state"], row["usage_json"], row["elapsed"])
        for row in db.execute("SELECT executor, kind, state, elapsed, usage_json FROM mesh_calls"):
            add(row["executor"], row["kind"], row["state"], row["usage_json"], row["elapsed"])
        for row in db.execute("SELECT recipient,meta_json FROM messages WHERE kind='consult'"):
            try:
                meta = json.loads(row["meta_json"] or "{}")
            except ValueError:
                continue
            if isinstance(meta, dict) and not meta.get("mesh_call_id") and "usage" in meta:
                add(row["recipient"], "legacy_consult", "DONE", meta["usage"], meta.get("elapsed"))
    for slot in by_agent.values():
        slot["elapsed_total"] = round(slot["elapsed_total"], 2)
        slot["usage_complete"] = not slot["usage_unknown"] and not slot["running"] and bool(slot["runs"])
    return by_agent


def cancel_running_items(db_path: Path | str, mission_id: str, by_agent: str, reason: str = "") -> list[dict]:
    """返回任务中仍在 RUNNING 的子任务 PID 列表，并将它们转为 CANCELLED 释放对应锁（配合外部终止进程树使用）。"""
    actor = by_agent.strip().lower()
    cancelled: list[dict] = []
    with transaction(db_path) as db:
        m = _load_mission(db, mission_id)
        if actor != "user" and actor != m["controller"]:
            raise MeshError("NOT_CONTROLLER", f"仅 user 或主控 {m['controller']} 可终止在途任务")
        now = time.time_ns()
        rows = db.execute(
            "SELECT item_id, executor, epoch, pid FROM work_items WHERE mission_id=? AND state='RUNNING'",
            (mission_id,),
        ).fetchall()
        for r in rows:
            cur = db.execute(
                """UPDATE work_items
                   SET state='CANCELLED', error_reason=?, updated_ns=?
                   WHERE item_id=? AND epoch=? AND state='RUNNING'""",
                (reason.strip() or "CANCELLED_BY_OPERATOR", now, r["item_id"], r["epoch"]),
            )
            if cur.rowcount == 1:
                _release_item_leases(db, m["workspace"], mission_id, r["item_id"], r["epoch"])
                _log_event(
                    db,
                    mission_id,
                    actor,
                    "ITEM_CANCELLED_RUNNING",
                    {"epoch": r["epoch"], "pid": r["pid"], "reason": reason},
                    item_id=r["item_id"],
                )
                cancelled.append(dict(r))
    return cancelled


def register_ephemeral_session(
    db_path: Path | str,
    mission_id: str,
    agent: str,
    session_id: str,
    source_agent: str = "",
    source_session_id: str = "",
) -> int:
    """登记本次任务期间新开的无痕临时会话，待项目完成后统一销毁。"""
    if not session_id or not session_id.strip():
        return 0
    with transaction(db_path) as db:
        cur = db.execute(
            """INSERT INTO ephemeral_sessions(
                   mission_id, agent, session_id, source_agent, source_session_id, status, created_ns
               ) VALUES(?,?,?,?,?,'ACTIVE',?)""",
            (
                mission_id.strip(),
                agent.strip().lower(),
                session_id.strip(),
                source_agent.strip().lower(),
                source_session_id.strip(),
                time.time_ns(),
            ),
        )
        _log_event(
            db,
            mission_id.strip(),
            agent.strip().lower(),
            "EPHEMERAL_SESSION_REGISTERED",
            {"session_id": session_id.strip(), "source_agent": source_agent, "source_session_id": source_session_id},
        )
        return int(cur.lastrowid or 0)


def list_ephemeral_sessions(
    db_path: Path | str,
    mission_id: str | None = None,
    only_active: bool = True,
) -> list[dict]:
    with transaction(db_path) as db:
        if only_active:
            rows = db.execute(
                """SELECT * FROM ephemeral_sessions
                   WHERE status='ACTIVE' AND (? IS NULL OR mission_id=?)
                   ORDER BY created_ns ASC""",
                (mission_id, mission_id),
            ).fetchall()
        else:
            rows = db.execute(
                """SELECT * FROM ephemeral_sessions
                   WHERE (? IS NULL OR mission_id=?)
                   ORDER BY created_ns ASC""",
                (mission_id, mission_id),
            ).fetchall()
        return [dict(r) for r in rows]


def mark_ephemeral_cleaned(db_path: Path | str, row_id: int, detail: dict | None = None) -> None:
    with transaction(db_path) as db:
        row = db.execute("SELECT mission_id, agent, session_id FROM ephemeral_sessions WHERE id=?", (row_id,)).fetchone()
        if not row:
            return
        db.execute(
            "UPDATE ephemeral_sessions SET status='CLEANED', cleaned_ns=? WHERE id=?",
            (time.time_ns(), row_id),
        )
        _log_event(
            db,
            row["mission_id"],
            row["agent"],
            "EPHEMERAL_SESSION_CLEANED",
            {"session_id": row["session_id"], **(detail or {})},
        )


def record_triage_assessment(
    db_path: Path | str,
    mission_id: str,
    assessed_by: str,
    plan_payload: dict,
    needs_user_approval: bool,
    proposed_roles: dict[str, str] | None = None,
    expected_version: int | None = None,
) -> dict:
    """落库保存指定大脑对 3+ 协同任务的初步轻重、分工及模型/思考强度评估结果。"""
    actor = assessed_by.strip().lower()
    new_gate = "PENDING_USER_APPROVAL" if needs_user_approval else "LIGHT_NO_CHANGE"
    with transaction(db_path) as db:
        m = _load_mission(db, mission_id)
        if expected_version is not None and expected_version != m["version"]:
            raise MeshError("CONCURRENT_MODIFICATION", "成员或方案已发生变化，请重新评估")
        if m["state"] != "ACTIVE":
            raise MeshError("MISSION_NOT_ACTIVE", f"任务状态为 {m['state']}，无法写入初判结果")
        updated_roles = dict(m["roles"])
        if proposed_roles:
            for k, v in proposed_roles.items():
                if k in m["allowed_members"] and str(v).strip():
                    updated_roles[k] = str(v).strip()
        now = time.time_ns()
        cur = db.execute(
            """UPDATE missions
               SET roles_json=?, upgrade_gate_state=?, upgrade_plan_json=?, version=version+1, updated_ns=?
               WHERE mission_id=? AND version=? AND state='ACTIVE'""",
            (
                json.dumps(updated_roles, ensure_ascii=False),
                new_gate,
                json.dumps(plan_payload, ensure_ascii=False),
                now,
                mission_id,
                m["version"],
            ),
        )
        if cur.rowcount != 1:
            raise MeshError("CONCURRENT_MODIFICATION", "初判结果写入冲突，请重试")
        _add_message(
            db,
            mission_id,
            "triage",
            actor,
            m["entry_agent"],
            plan_payload.get("question_for_user") or plan_payload.get("summary_reason", "已完成初步评估"),
            meta={"upgrade_gate_state": new_gate, "needs_user_approval": needs_user_approval},
        )
        _log_event(
            db,
            mission_id,
            actor,
            "BRAIN_TRIAGE_RECORDED",
            {
                "upgrade_gate_state": new_gate,
                "needs_user_approval": needs_user_approval,
                "is_heavy": plan_payload.get("is_heavy"),
                "task_intensity": plan_payload.get("task_intensity"),
            },
        )
        return _load_mission(db, mission_id)


def confirm_upgrade_plan(
    db_path: Path | str,
    mission_id: str,
    by_agent: str,
    decision: str,
    effective_config: dict[str, dict],
    updated_roles: dict[str, str] | None = None,
    note: str = "",
    expected_version: int | None = None,
) -> dict:
    """入口智能体（或 user / 主控）记录用户对模型/思考强度方案的确认结果并解锁执行闸门。"""
    actor = by_agent.strip().lower()
    dec = decision.strip().lower()
    gate_map = {
        "approve": "APPROVED_UPGRADE",
        "keep-default": "KEEP_DEFAULT",
        "custom": "APPROVED_CUSTOM",
    }
    if dec not in gate_map:
        raise MeshError("INVALID_DECISION", f"不支持的确认决策：{decision}（可选 approve / keep-default / custom）")
    next_gate = gate_map[dec]
    with transaction(db_path) as db:
        m = _load_mission(db, mission_id)
        if expected_version is not None and expected_version != m["version"]:
            raise MeshError("CONCURRENT_MODIFICATION", "成员或方案已发生变化，请重新评估")
        if m["state"] != "ACTIVE":
            raise MeshError("MISSION_NOT_ACTIVE", f"任务状态为 {m['state']}，无法确认升级方案")
        if m["upgrade_gate_state"] not in ("PENDING_USER_APPROVAL", "LIGHT_NO_CHANGE"):
            raise MeshError("TRIAGE_REQUIRED" if not m["upgrade_plan"] else "PLAN_ALREADY_CONFIRMED",
                            "请先针对当前成员重新评估，再确认本轮方案")
        if actor not in ("user", m["entry_agent"], m["controller"]):
            raise MeshError(
                "CONFIRM_FORBIDDEN",
                f"仅用户所在入口智能体（{m['entry_agent']}）、主控（{m['controller']}）或 user 可提交确认，拒绝 {actor}",
            )
        plan = dict(m.get("upgrade_plan") or {})
        plan["user_decision"] = dec
        plan["confirmed_by"] = actor
        plan["user_note"] = note.strip()
        plan["confirmed_ns"] = time.time_ns()
        plan["effective_config"] = effective_config

        roles = dict(m["roles"])
        if updated_roles:
            for k, v in updated_roles.items():
                if k in m["allowed_members"] and str(v).strip():
                    roles[k] = str(v).strip()

        now = time.time_ns()
        cur = db.execute(
            """UPDATE missions
               SET roles_json=?, upgrade_gate_state=?, upgrade_plan_json=?, version=version+1, updated_ns=?
               WHERE mission_id=? AND version=? AND state='ACTIVE'""",
            (
                json.dumps(roles, ensure_ascii=False),
                next_gate,
                json.dumps(plan, ensure_ascii=False),
                now,
                mission_id,
                m["version"],
            ),
        )
        if cur.rowcount != 1:
            raise MeshError("CONCURRENT_MODIFICATION", "升级确认并发冲突，请重试")
        _add_message(
            db,
            mission_id,
            "upgrade_confirm",
            actor,
            m["controller"],
            f"用户已确认模型/思考强度方案：{dec}" + (f"（备注：{note.strip()}）" if note.strip() else ""),
            meta={"decision": dec, "upgrade_gate_state": next_gate, "effective_config": effective_config},
        )
        _log_event(
            db,
            mission_id,
            actor,
            "UPGRADE_PLAN_CONFIRMED",
            {"decision": dec, "upgrade_gate_state": next_gate, "effective_config": effective_config, "note": note.strip()},
        )
        return _load_mission(db, mission_id)


def list_missions(db_path: Path | str) -> list[dict]:
    with transaction(db_path) as db:
        rows = db.execute("SELECT * FROM missions ORDER BY updated_ns DESC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["user_allowed_members"] = json.loads(d["user_allowed_members"])
            d["allowed_members"] = json.loads(d["allowed_members"])
            d["roles"] = json.loads(d["roles_json"])
            d["allow_expand"] = bool(d["allow_expand"])
            d["upgrade_gate_state"] = d.get("upgrade_gate_state") or "NOT_APPLICABLE"
            d["upgrade_plan"] = json.loads(d.get("upgrade_plan_json") or "{}")
            d.pop("upgrade_plan_json", None)
            d["completion"] = _completion_check(db, d)
            out.append(d)
        return out


def filter_concurrent_peer_changes(
    db_path: Path | str,
    workspace: Path | str,
    my_item_id: str | None,
    started_ns: int,
    changed_files: list[str],
    outside_files: list[str],
    observed_hashes: dict[str, str] | None = None,
) -> tuple[list[str], list[str]]:
    """过滤并发兄弟 edit 任务在其合法授权范围内产生的改动（通过活跃租约锁 + 完结 SHA-256 哈希精确归因，零竞态盲区）。"""
    if not outside_files:
        return changed_files, outside_files
    ws = str(Path(workspace).resolve())
    obs = observed_hashes or {}
    my_id = my_item_id or ""

    with transaction(db_path) as db:
        # 1) 当前仍处于 RUNNING 且持有合法 file_lease 的并发兄弟任务
        active_leases = db.execute(
            """SELECT l.rel_path
               FROM file_leases l
               JOIN work_items w ON w.item_id = l.item_id
               WHERE l.workspace=? AND l.item_id != ? AND w.state='RUNNING'""",
            (ws, my_id),
        ).fetchall()
        active_lease_paths = [r["rel_path"] for r in active_leases]

        # 2) 在本任务启动后（updated_ns >= started_ns）已完结提交的并发兄弟 edit 任务及其 SHA-256 文件指纹
        peer_items = db.execute(
            """SELECT w.allow_paths, w.changed_files, w.changed_hashes
               FROM work_items w
               JOIN missions m ON m.mission_id = w.mission_id
               WHERE m.workspace=? AND w.mode='edit' AND w.item_id != ?
                 AND w.updated_ns >= ? AND w.state IN ('READY_FOR_REVIEW', 'ACCEPTED')""",
            (ws, my_id, started_ns),
        ).fetchall()

    parsed_peers = []
    for pr in peer_items:
        parsed_peers.append(
            (
                json.loads(pr["allow_paths"] or "[]"),
                set(json.loads(pr["changed_files"] or "[]")),
                json.loads(pr["changed_hashes"] or "{}"),
            )
        )

    peer_owned: set[str] = set()
    for rel in outside_files:
        if any(paths_conflict(rel, lp) for lp in active_lease_paths):
            peer_owned.add(rel)
            continue
        cur_h = obs.get(rel)
        for p_allows, p_changed, p_hashes in parsed_peers:
            if rel in p_changed and any(paths_conflict(rel, ap) for ap in p_allows):
                rec_h = p_hashes.get(rel)
                # 若双方均记录了 SHA-256 指纹，必须完全一致才豁免（若慢任务事后篡改了快任务的文件，指纹失配仍会被抓获！）
                if cur_h and rec_h:
                    if cur_h == rec_h:
                        peer_owned.add(rel)
                        break
                else:
                    peer_owned.add(rel)
                    break

    if not peer_owned:
        return changed_files, outside_files
    return (
        [f for f in changed_files if f not in peer_owned],
        [f for f in outside_files if f not in peer_owned],
    )


def _row_to_item(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["allow_paths"] = json.loads(d["allow_paths"])
    d["depends_on"] = json.loads(d["depends_on"])
    d["call_chain"] = json.loads(d["call_chain"])
    d["changed_files"] = json.loads(d["changed_files"])
    d["outside_files"] = json.loads(d["outside_files"])
    d["usage"] = json.loads(d["usage_json"]) if d.get("usage_json") else None
    d.pop("usage_json", None)
    return d
