"""跨智能体历史对话检索、上下文提取与无痕临时会话销毁引擎（0 模型消耗只读读取）。

支持：
1. Gemini / Antigravity（桌面 App + agy CLI 双库）：
   - 只读检索 conversation_summaries.db（标题 + FTS5 全文检索），
   - 提取 brain/<id>/.system_generated/logs/transcript.jsonl 或降级读 FTS 正文。
2. Codex（App + CLI）：
   - 版本自适应发现最新 state_*.sqlite (threads) 与 thread_history_*.sqlite (thread_items)，
   - 若未来库表变动自动降级读取 rollout_path JSONL。
3. DSH（DeepSeek Harness）：
   - 使用 Python 3.14 标准库 compression.zstd 流式读取 session*.jsonl.zstd（及未压缩 .jsonl），
   - 提取 session/title、user/message、assistant/message，支持按工作区与关键词秒级检索。
4. 无痕销毁（Zero-Trace Ephemeral Cleanup）：
   - Gemini/Claude：调用官方 `agy conversations clean -y <id>` 精准删除本次临时新建的对话；
   - Codex：原生 `--ephemeral` 不落盘；
   - DSH：双重校验后仅删除本次临时创建的 `session-<uuid>` 目录及对应 `projcache` 文件，绝不触碰原历史。
"""
from __future__ import annotations

from compression import zstd
import datetime as dt
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import time
from typing import Any

from resilience import detect_system_proxy_env, discover_agy_binary, discover_codex_home, discover_dsh_home

NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

SENSITIVE_PATTERNS = [
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-+/=]{12,}"), r"\1<REDACTED>"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"), "sk-<REDACTED>"),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b"), "AIza<REDACTED>"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "gh_<REDACTED>"),
    (re.compile(r"(?i)(x-antigravity-csrf-token\s*[:=]\s*)[^\s\"',;]+"), r"\1<REDACTED>"),
    (re.compile(r"(?i)((?:api[_-]?key|secret|password|token)\s*[:=]\s*['\"]?)([A-Za-z0-9._\-+/=]{16,})"), r"\1<REDACTED>"),
]


def sanitize_text(text: str) -> str:
    """对跨智能体传递的上下文自动脱敏常见密钥/Token，防止凭据泄漏。"""
    if not text:
        return ""
    out = text
    for pat, repl in SENSITIVE_PATTERNS:
        out = pat.sub(repl, out)
    return out


def _iso_from_epoch(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        return val
    try:
        num = float(val)
        if num > 1e15:  # ns
            num /= 1e9
        elif num > 1e12:  # ms
            num /= 1e3
        return dt.datetime.fromtimestamp(num, tz=dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    except Exception:
        return str(val)


INTERNAL_MESH_PREFIXES = (
    "【四体去中心化协作内核",
    "【无痕跨对话情报采集",
    "【多体情报采集",
    "【对等咨询】",
)


def _is_internal_mesh_text(text: str) -> bool:
    s = (text or "").lstrip()
    return any(s.startswith(p) for p in INTERNAL_MESH_PREFIXES)


def _match_score(query: str, title: str, workspace: str, body: str) -> int:
    """计算关键词匹配分（支持空格拆多词，全部命中加高分，标题命中权重最高）。"""
    q = (query or "").strip().lower()
    if not q:
        return 1
    terms = [t for t in re.split(r"\s+", q) if t]
    tl = (title or "").lower()
    wl = (workspace or "").lower()
    bl = (body or "").lower()
    score = 0
    matched_terms = 0
    for term in terms:
        hit = False
        if term in tl:
            score += 10
            hit = True
        if term in wl:
            score += 5
            hit = True
        if term in bl:
            score += 3
            hit = True
        if hit:
            matched_terms += 1
    if matched_terms == 0:
        return 0
    if matched_terms == len(terms):
        score += 8
    return score


def _open_sqlite_ro(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _latest_versioned_file(folder: Path, pattern: str) -> Path | None:
    files = list(folder.glob(pattern))
    if not files:
        return None

    def _ver_key(p: Path) -> tuple[int, float]:
        nums = re.findall(r"\d+", p.stem)
        ver = int(nums[-1]) if nums else 0
        return (ver, p.stat().st_mtime)

    files.sort(key=_ver_key, reverse=True)
    return files[0]


# ==============================================================================
# 1. Antigravity / Gemini (App + CLI)
# ==============================================================================

def _antigravity_roots() -> list[tuple[str, Path]]:
    home = Path.home()
    roots = [
        ("antigravity_app", home / ".gemini" / "antigravity"),
        ("antigravity_cli", home / ".gemini" / "antigravity-cli"),
    ]
    return [(label, p) for label, p in roots if p.is_dir()]


def _find_gemini_sessions(query: str, workspace_filter: str = "", limit: int = 8) -> list[dict]:
    results: list[dict] = []
    seen: set[str] = set()
    wf = (workspace_filter or "").strip().lower()

    for source_label, base in _antigravity_roots():
        db_path = base / "conversation_summaries.db"
        if not db_path.is_file():
            continue
        try:
            conn = _open_sqlite_ro(db_path)
        except sqlite3.Error:
            continue
        try:
            fts_hits: dict[str, str] = {}
            if query.strip():
                try:
                    terms = [t for t in re.split(r"\s+", query.strip()) if t]
                    and_q = " ".join('"' + t.replace('"', '""') + '"' for t in terms)
                    for r in conn.execute(
                        "SELECT conversation_id, title, substr(user_body, 1, 300) AS ub, substr(agent_body, 1, 300) AS ab FROM conversations_fts WHERE conversations_fts MATCH ? LIMIT 40",
                        (and_q,),
                    ):
                        fts_hits[r["conversation_id"]] = f"{r['ub'] or ''} {r['ab'] or ''}".strip()
                    if not fts_hits and len(terms) > 1:
                        or_q = " OR ".join('"' + t.replace('"', '""') + '"' for t in terms)
                        for r in conn.execute(
                            "SELECT conversation_id, title, substr(user_body, 1, 300) AS ub, substr(agent_body, 1, 300) AS ab FROM conversations_fts WHERE conversations_fts MATCH ? LIMIT 40",
                            (or_q,),
                        ):
                            fts_hits[r["conversation_id"]] = f"{r['ub'] or ''} {r['ab'] or ''}".strip()
                except sqlite3.Error:
                    pass

            rows = conn.execute(
                "SELECT conversation_id, title, preview, step_count, last_modified_time, workspace_uris FROM conversation_summaries ORDER BY last_modified_time DESC LIMIT 150"
            ).fetchall()
            row_map = {r["conversation_id"]: r for r in rows}
            # 若 FTS5 命中了不在最近 150 条内的更早期对话，直接补查合并，防止漏查
            missing_fts_ids = [cid for cid in fts_hits if cid not in row_map]
            if missing_fts_ids:
                placeholders = ",".join("?" for _ in missing_fts_ids)
                extra_rows = conn.execute(
                    f"SELECT conversation_id, title, preview, step_count, last_modified_time, workspace_uris FROM conversation_summaries WHERE conversation_id IN ({placeholders})",
                    missing_fts_ids,
                ).fetchall()
                for er in extra_rows:
                    row_map[er["conversation_id"]] = er

            for r in row_map.values():
                cid = r["conversation_id"]
                if cid in seen:
                    continue
                title = r["title"] or ""
                preview = r["preview"] or ""
                ws = r["workspace_uris"] or ""
                if wf and wf not in ws.lower():
                    continue
                extra_body = fts_hits.get(cid, "")
                score = _match_score(query, title, ws, preview + " " + extra_body)
                if cid in fts_hits:
                    score += 6
                if query.strip() and score == 0:
                    continue
                seen.add(cid)
                results.append(
                    {
                        "agent": "gemini",
                        "source": source_label,
                        "session_id": cid,
                        "title": title or preview[:50] or cid,
                        "workspace": ws,
                        "updated_at": str(r["last_modified_time"] or ""),
                        "preview": sanitize_text(preview[:240]),
                        "step_count": r["step_count"],
                        "score": score,
                    }
                )
        except sqlite3.Error:
            continue
        finally:
            conn.close()

    results.sort(key=lambda x: (x["score"], x["updated_at"]), reverse=True)
    return results[:limit]


def _extract_gemini_turns(session_id: str) -> tuple[dict, list[dict]]:
    meta = {"agent": "gemini", "session_id": session_id, "title": "", "workspace": "", "updated_at": "", "source": ""}
    turns: list[dict] = []
    # 防路径穿越：严格校验 Antigravity 对话 ID 格式
    if not re.fullmatch(r"[0-9a-fA-F\-]{8,64}", (session_id or "").strip()):
        return meta, turns

    for source_label, base in _antigravity_roots():
        base_resolved = base.resolve()
        db_path = base / "conversation_summaries.db"
        found_in_db = False
        if db_path.is_file():
            try:
                conn = _open_sqlite_ro(db_path)
                row = conn.execute(
                    "SELECT conversation_id, title, preview, last_modified_time, workspace_uris FROM conversation_summaries WHERE conversation_id=?",
                    (session_id,),
                ).fetchone()
                if row:
                    found_in_db = True
                    meta.update(
                        {
                            "source": source_label,
                            "title": row["title"] or "",
                            "workspace": row["workspace_uris"] or "",
                            "updated_at": str(row["last_modified_time"] or ""),
                            "preview": row["preview"] or "",
                        }
                    )
                conn.close()
            except sqlite3.Error:
                pass

        transcript = base / "brain" / session_id / ".system_generated" / "logs" / "transcript.jsonl"
        if transcript.is_file() and transcript.resolve().is_relative_to(base_resolved):
            meta["source"] = meta["source"] or source_label
            for line in transcript.read_text("utf-8", "replace").splitlines():
                if not line.strip():
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                tp = ev.get("type")
                content = ev.get("content")
                if tp == "USER_INPUT" and isinstance(content, str) and content.strip():
                    turns.append({"role": "user", "text": content.strip(), "at": ev.get("created_at", "")})
                elif tp == "PLANNER_RESPONSE" and isinstance(content, str) and content.strip():
                    turns.append({"role": "assistant", "text": content.strip(), "at": ev.get("created_at", "")})
            if turns:
                return meta, turns

        # 降级：从 conversations_fts 读取 user_body / agent_body
        if found_in_db and db_path.is_file():
            try:
                conn = _open_sqlite_ro(db_path)
                chunks = conn.execute(
                    "SELECT user_body, agent_body FROM conversations_fts WHERE conversation_id=? ORDER BY chunk_index ASC",
                    (session_id,),
                ).fetchall()
                for ch in chunks:
                    if ch["user_body"] and str(ch["user_body"]).strip():
                        turns.append({"role": "user", "text": str(ch["user_body"]).strip(), "at": ""})
                    if ch["agent_body"] and str(ch["agent_body"]).strip():
                        turns.append({"role": "assistant", "text": str(ch["agent_body"]).strip(), "at": ""})
                conn.close()
            except sqlite3.Error:
                pass
            if turns:
                return meta, turns
            if meta.get("preview"):
                return meta, [{"role": "summary", "text": str(meta["preview"]), "at": meta["updated_at"]}]

    return meta, turns


# ==============================================================================
# 2. Codex (App + CLI)
# ==============================================================================

def _find_codex_sessions(config: dict, query: str, workspace_filter: str = "", limit: int = 8) -> list[dict]:
    chome = discover_codex_home(config)
    if not chome:
        return []
    wf = (workspace_filter or "").strip().lower()
    results: list[dict] = []

    # 当带关键词检索时，同步查 thread_history_*.sqlite 的对话正文（覆盖中后段讨论，避免只查标题漏查）
    body_hits: dict[str, str] = {}
    if query.strip():
        hist_db = _latest_versioned_file(chome, "thread_history_*.sqlite")
        if hist_db and hist_db.is_file():
            try:
                hconn = _open_sqlite_ro(hist_db)
                terms = [t for t in re.split(r"\s+", query.strip()) if t]
                if terms:
                    like_clauses = " AND ".join("lower(item_json) LIKE ?" for _ in terms)
                    params = [f"%{t.lower()}%" for t in terms]
                    hrows = hconn.execute(
                        f"SELECT thread_id, substr(item_json, 1, 240) AS snip FROM thread_items WHERE item_type IN ('userMessage', 'agentMessage') AND ({like_clauses}) GROUP BY thread_id LIMIT 40",
                        params,
                    ).fetchall()
                    for hr in hrows:
                        body_hits[str(hr["thread_id"])] = str(hr["snip"] or "")
                hconn.close()
            except sqlite3.Error:
                pass

    state_db = _latest_versioned_file(chome, "state_*.sqlite")
    if state_db and state_db.is_file():
        try:
            conn = _open_sqlite_ro(state_db)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(threads)")}
            sel_cols = [c for c in ("id", "title", "name", "preview", "first_user_message", "cwd", "updated_at", "rollout_path", "archived") if c in cols]
            if "id" in sel_cols:
                order_col = "updated_at" if "updated_at" in cols else "rowid"
                rows = conn.execute(f"SELECT {', '.join(sel_cols)} FROM threads ORDER BY {order_col} DESC LIMIT 200").fetchall()
                row_map = {str(r["id"]): dict(r) for r in rows}
                missing_body_ids = [tid for tid in body_hits if tid not in row_map]
                if missing_body_ids:
                    ph = ",".join("?" for _ in missing_body_ids)
                    extra_rows = conn.execute(
                        f"SELECT {', '.join(sel_cols)} FROM threads WHERE id IN ({ph})",
                        missing_body_ids,
                    ).fetchall()
                    for er in extra_rows:
                        row_map[str(er["id"])] = dict(er)

                for tid, rd in row_map.items():
                    cwd = str(rd.get("cwd") or "")
                    if wf and wf not in cwd.lower():
                        continue
                    title = str(rd.get("title") or rd.get("name") or rd.get("first_user_message") or "")[:120]
                    body = " ".join(str(rd.get(k) or "") for k in ("preview", "first_user_message", "name")) + " " + body_hits.get(tid, "")
                    score = _match_score(query, title, cwd, body)
                    if tid in body_hits:
                        score += 5
                    if query.strip() and score == 0:
                        continue
                    results.append(
                        {
                            "agent": "codex",
                            "source": state_db.name,
                            "session_id": tid,
                            "title": sanitize_text(title or tid),
                            "workspace": cwd,
                            "updated_at": _iso_from_epoch(rd.get("updated_at")),
                            "preview": sanitize_text(str(rd.get("preview") or rd.get("first_user_message") or "")[:240]),
                            "rollout_path": str(rd.get("rollout_path") or ""),
                            "score": score,
                        }
                    )
            conn.close()
        except sqlite3.Error:
            pass

    # 降级：若 state_*.sqlite 不可用，直接扫描 sessions/**/*.jsonl
    if not results and (chome / "sessions").is_dir():
        for jf in sorted((chome / "sessions").rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:60]:
            try:
                head_lines = jf.read_text("utf-8", "replace").splitlines()[:15]
                sid = jf.stem
                cwd = ""
                first_msg = ""
                for ln in head_lines:
                    obj = json.loads(ln)
                    if obj.get("type") == "session_meta" and isinstance(obj.get("payload"), dict):
                        sid = str(obj["payload"].get("id") or sid)
                        cwd = str(obj["payload"].get("cwd") or cwd)
                    elif not first_msg and obj.get("type") in ("event_msg", "response_item"):
                        first_msg = json.dumps(obj.get("payload", ""), ensure_ascii=False)[:200]
                if wf and wf not in cwd.lower():
                    continue
                score = _match_score(query, sid, cwd, first_msg)
                if query.strip() and score == 0:
                    continue
                results.append(
                    {
                        "agent": "codex",
                        "source": "codex_rollout_jsonl",
                        "session_id": sid,
                        "title": sanitize_text(first_msg[:80] or sid),
                        "workspace": cwd,
                        "updated_at": _iso_from_epoch(jf.stat().st_mtime),
                        "preview": sanitize_text(first_msg[:240]),
                        "rollout_path": str(jf),
                        "score": score,
                    }
                )
            except Exception:
                continue

    results.sort(key=lambda x: (x["score"], x["updated_at"]), reverse=True)
    return results[:limit]


def _extract_codex_text_from_item(item_type: str, item_json: str) -> tuple[str, str] | None:
    try:
        obj = json.loads(item_json)
    except ValueError:
        return None
    if item_type == "userMessage":
        parts = []
        content = obj.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for c in content:
                if isinstance(c, dict) and isinstance(c.get("text"), str):
                    parts.append(c["text"])
        txt = "\n".join(parts).strip()
        return ("user", txt) if txt else None
    if item_type == "agentMessage":
        txt = obj.get("text")
        if isinstance(txt, str) and txt.strip():
            return ("assistant", txt.strip())
    return None


def _extract_codex_turns(config: dict, session_id: str) -> tuple[dict, list[dict]]:
    chome = discover_codex_home(config)
    meta = {"agent": "codex", "session_id": session_id, "title": "", "workspace": "", "updated_at": "", "source": ""}
    turns: list[dict] = []
    if not chome:
        return meta, turns

    rollout_path = ""
    state_db = _latest_versioned_file(chome, "state_*.sqlite")
    if state_db and state_db.is_file():
        try:
            conn = _open_sqlite_ro(state_db)
            row = conn.execute("SELECT * FROM threads WHERE id=?", (session_id,)).fetchone()
            if row:
                rd = dict(row)
                meta.update(
                    {
                        "source": state_db.name,
                        "title": str(rd.get("title") or rd.get("name") or ""),
                        "workspace": str(rd.get("cwd") or ""),
                        "updated_at": _iso_from_epoch(rd.get("updated_at")),
                        "preview": str(rd.get("preview") or ""),
                    }
                )
                rollout_path = str(rd.get("rollout_path") or "")
            conn.close()
        except sqlite3.Error:
            pass

    hist_db = _latest_versioned_file(chome, "thread_history_*.sqlite")
    if hist_db and hist_db.is_file():
        try:
            conn = _open_sqlite_ro(hist_db)
            rows = conn.execute(
                """SELECT item_type, item_json, created_at_ms
                   FROM thread_items
                   WHERE thread_id=? AND item_type IN ('userMessage', 'agentMessage')
                   ORDER BY rollout_ordinal ASC, created_at_ms ASC""",
                (session_id,),
            ).fetchall()
            for r in rows:
                parsed = _extract_codex_text_from_item(r["item_type"], r["item_json"])
                if parsed:
                    turns.append({"role": parsed[0], "text": parsed[1], "at": _iso_from_epoch(r["created_at_ms"])})
            conn.close()
        except sqlite3.Error:
            pass

    # 降级：从 rollout_path 原始 JSONL 读取
    if not turns and rollout_path and Path(rollout_path).is_file():
        meta["source"] = meta["source"] or "codex_rollout_jsonl"
        for line in Path(rollout_path).read_text("utf-8", "replace").splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            payload = ev.get("payload")
            if not isinstance(payload, dict):
                continue
            if ev.get("type") == "response_item" and payload.get("type") == "message":
                role = payload.get("role")
                if role in ("user", "assistant"):
                    chunks = []
                    for c in payload.get("content") or []:
                        if isinstance(c, dict) and isinstance(c.get("text"), str):
                            chunks.append(c["text"])
                    txt = "\n".join(chunks).strip()
                    if txt:
                        turns.append({"role": role, "text": txt, "at": str(ev.get("timestamp") or "")})

    if not turns and meta.get("preview"):
        turns.append({"role": "summary", "text": str(meta["preview"]), "at": meta["updated_at"]})
    return meta, turns


# ==============================================================================
# 3. DSH (DeepSeek Harness, Python 3.14 stdlib compression.zstd)
# ==============================================================================

def _extract_dsh_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") in ("text", "output_text", "input_text", None):
                t = item.get("text")
                if isinstance(t, str) and t.strip():
                    parts.append(t.strip())
        return "\n".join(parts).strip()
    return ""


def _iter_dsh_session_lines(path: Path):
    if path.suffix == ".zstd":
        with zstd.open(path, "rt", encoding="utf-8", errors="replace") as f:
            for line in f:
                yield line
    else:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                yield line


def _scan_dsh_file_header(path: Path, query: str = "", max_lines: int = 120) -> dict | None:
    """流式读取 DSH 会话文件：无查询时仅读头部；带关键词时流式穿透正文防漏查（命中全部词即提前退出）。"""
    sid = path.parent.name if path.parent.name.startswith("session-") else path.stem
    cwd = ""
    title = ""
    first_user = ""
    created_at = ""
    matched_snippet = ""
    terms = [t for t in re.split(r"\s+", (query or "").strip().lower()) if t]
    seen_terms: set[str] = set()
    scan_cap = 4000 if terms else max_lines * 4
    try:
        for idx, line in enumerate(_iter_dsh_session_lines(path)):
            if not terms and idx >= max_lines and title and first_user:
                break
            if terms and title and first_user and len(seen_terms) >= len(terms):
                break
            if idx >= scan_cap:
                break
            s = line.strip()
            if not s or not s.startswith("{"):
                continue
            # 快速跳过与查询无关的中间事件行（避免对工具调用大行做无谓 JSON 解析）
            if terms and idx >= max_lines and title and first_user:
                low_line = s.lower()
                hit_here = [t for t in terms if t in low_line]
                if not hit_here:
                    continue
                seen_terms.update(hit_here)
                if not matched_snippet:
                    try:
                        ev_m = json.loads(s)
                        tp_m = ev_m.get("type")
                        if tp_m == "user/message" and isinstance(ev_m.get("data"), dict):
                            matched_snippet = _extract_dsh_text(ev_m["data"].get("content"))[:240]
                        elif tp_m == "assistant/message" and isinstance(ev_m.get("data"), dict):
                            msg = ev_m["data"].get("message")
                            matched_snippet = _extract_dsh_text(msg.get("content") if isinstance(msg, dict) else ev_m["data"].get("content"))[:240]
                    except ValueError:
                        pass
                continue
            try:
                ev = json.loads(s)
            except ValueError:
                continue
            tp = ev.get("type")
            if tp == "session":
                sid = str(ev.get("id") or sid)
                cwd = str(ev.get("cwd") or cwd)
                created_at = _iso_from_epoch(ev.get("createdAt"))
                if terms:
                    seen_terms.update(t for t in terms if t in cwd.lower())
            elif tp == "session/title":
                d = ev.get("data")
                if isinstance(d, dict) and isinstance(d.get("title"), str) and d["title"].strip():
                    title = d["title"].strip()
                    if terms:
                        seen_terms.update(t for t in terms if t in title.lower())
            elif tp == "user/message":
                d = ev.get("data")
                if isinstance(d, dict):
                    txt = _extract_dsh_text(d.get("content"))
                    if txt:
                        if not first_user:
                            first_user = txt[:320]
                        if terms:
                            low_txt = txt.lower()
                            hit_here = [t for t in terms if t in low_txt]
                            if hit_here:
                                seen_terms.update(hit_here)
                                if not matched_snippet:
                                    matched_snippet = txt[:240]
            elif tp == "assistant/message" and terms:
                d = ev.get("data")
                if isinstance(d, dict):
                    msg = d.get("message")
                    txt = _extract_dsh_text(msg.get("content") if isinstance(msg, dict) else d.get("content"))
                    if txt:
                        low_txt = txt.lower()
                        hit_here = [t for t in terms if t in low_txt]
                        if hit_here:
                            seen_terms.update(hit_here)
                            if not matched_snippet:
                                matched_snippet = txt[:240]
    except Exception:
        return None
    return {
        "session_id": sid,
        "cwd": cwd,
        "title": title or first_user[:70] or sid,
        "preview": first_user[:240],
        "matched_snippet": matched_snippet,
        "body_hit_count": len(seen_terms),
        "created_at": created_at,
        "updated_at": _iso_from_epoch(path.stat().st_mtime),
        "path": str(path),
    }


def _find_dsh_sessions(config: dict, query: str, workspace_filter: str = "", limit: int = 8) -> list[dict]:
    dsh_home = discover_dsh_home(config)
    if not dsh_home or not (dsh_home / "sessions").is_dir():
        return []
    wf = (workspace_filter or "").strip().lower()
    sess_root = dsh_home / "sessions"
    files = [
        p
        for p in sess_root.rglob("session*.jsonl*")
        if p.is_file() and (p.name.endswith(".jsonl.zstd") or p.name.endswith(".jsonl"))
    ]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)

    results: list[dict] = []
    for fp in files[:250]:
        info = _scan_dsh_file_header(fp, query=query)
        if not info:
            continue
        if wf and wf not in (info["cwd"] or "").lower():
            continue
        body_text = f"{info['preview']} {info.get('matched_snippet', '')}".strip()
        score = _match_score(query, info["title"], info["cwd"], body_text)
        if query.strip() and info.get("body_hit_count", 0) > 0:
            score += 3 * info["body_hit_count"]
        if query.strip() and score == 0:
            continue
        results.append(
            {
                "agent": "dsh",
                "source": fp.name,
                "session_id": info["session_id"],
                "title": sanitize_text(info["title"]),
                "workspace": info["cwd"],
                "updated_at": info["updated_at"],
                "preview": sanitize_text(info["preview"]),
                "path": info["path"],
                "score": score,
            }
        )

    results.sort(key=lambda x: (x["score"], x["updated_at"]), reverse=True)
    return results[:limit]


def _extract_dsh_turns(config: dict, session_id: str) -> tuple[dict, list[dict]]:
    dsh_home = discover_dsh_home(config)
    meta = {"agent": "dsh", "session_id": session_id, "title": "", "workspace": "", "updated_at": "", "source": ""}
    turns: list[dict] = []
    if not dsh_home or not (dsh_home / "sessions").is_dir():
        return meta, turns

    sess_root = (dsh_home / "sessions").resolve()
    target_file: Path | None = None
    # 校验 session_id 防止路径穿越或通配符注入，并按两层目录直接定位（<slug>/<session_id>）
    if not re.fullmatch(r"session-[0-9a-fA-F\-]{8,64}", session_id):
        return meta, turns
    for slug_dir in sess_root.iterdir():
        if not slug_dir.is_dir() or slug_dir.is_symlink():
            continue
        cand_dir = slug_dir / session_id
        if cand_dir.is_dir() and not cand_dir.is_symlink() and cand_dir.resolve().is_relative_to(sess_root):
            cands = sorted(cand_dir.glob("session*.jsonl*"), key=lambda p: p.stat().st_mtime, reverse=True)
            if cands:
                target_file = cands[0]
                break
    if not target_file:
        return meta, turns

    meta["source"] = target_file.name
    meta["updated_at"] = _iso_from_epoch(target_file.stat().st_mtime)
    try:
        for line in _iter_dsh_session_lines(target_file):
            s = line.strip()
            if not s or not s.startswith("{"):
                continue
            try:
                ev = json.loads(s)
            except ValueError:
                continue
            tp = ev.get("type")
            if tp == "session":
                meta["workspace"] = str(ev.get("cwd") or meta["workspace"])
            elif tp == "session/title":
                d = ev.get("data")
                if isinstance(d, dict) and isinstance(d.get("title"), str) and d["title"].strip():
                    meta["title"] = d["title"].strip()
            elif tp == "user/message":
                d = ev.get("data")
                if isinstance(d, dict):
                    txt = _extract_dsh_text(d.get("content"))
                    if txt:
                        turns.append({"role": "user", "text": txt, "at": _iso_from_epoch(ev.get("time"))})
            elif tp == "assistant/message":
                d = ev.get("data")
                if isinstance(d, dict):
                    msg = d.get("message")
                    txt = _extract_dsh_text(msg.get("content") if isinstance(msg, dict) else d.get("content"))
                    if txt:
                        turns.append({"role": "assistant", "text": txt, "at": _iso_from_epoch(ev.get("time"))})
    except Exception:
        pass
    return meta, turns


# ==============================================================================
# 统一对外接口：find / fetch / format / cleanup_ephemeral
# ==============================================================================

def find_sessions(
    config: dict,
    query: str = "",
    agent: str = "all",
    workspace: str = "",
    limit: int = 8,
    include_internal: bool = False,
) -> list[dict]:
    """跨智能体（gemini / dsh / codex / all）零消耗只读检索历史对话（默认过滤内部子任务碎片）。"""
    target = (agent or "all").strip().lower()
    if target == "claude":
        if config.get("agents", {}).get("claude", {}).get("driver") == "claude-code":
            raise ValueError("暂不支持 Claude Code 历史检索")
        # Claude 经由 agy 运行，会话存储在 antigravity 库中
        target = "gemini"
    scan_limit = max(limit * 3, 20)
    out: list[dict] = []
    if target in ("all", "gemini"):
        out.extend(_find_gemini_sessions(query, workspace_filter=workspace, limit=scan_limit))
    if target in ("all", "dsh"):
        out.extend(_find_dsh_sessions(config, query, workspace_filter=workspace, limit=scan_limit))
    if target in ("all", "codex"):
        out.extend(_find_codex_sessions(config, query, workspace_filter=workspace, limit=scan_limit))

    filtered: list[dict] = []
    for item in out:
        is_int = _is_internal_mesh_text(item.get("preview", "")) or _is_internal_mesh_text(item.get("title", ""))
        item["is_internal_mesh"] = is_int
        if is_int and not include_internal:
            continue
        filtered.append(item)

    filtered.sort(key=lambda x: (x.get("score", 0), x.get("updated_at", "")), reverse=True)
    return filtered[:limit]


def fetch_session_context(
    config: dict,
    agent: str,
    session_id: str,
    max_turns: int = 12,
    max_chars: int = 12000,
) -> dict:
    """只读提取指定历史对话的干净脱敏上下文（保留首轮意图 + 最近若干轮核心对话）。"""
    ag = agent.strip().lower()
    if ag == "claude" and config.get("agents", {}).get("claude", {}).get("driver") == "claude-code":
        raise ValueError("暂不支持 Claude Code 历史读取")
    if ag in ("gemini", "claude"):
        meta, turns = _extract_gemini_turns(session_id)
    elif ag == "codex":
        meta, turns = _extract_codex_turns(config, session_id)
    elif ag == "dsh":
        meta, turns = _extract_dsh_turns(config, session_id)
    else:
        raise ValueError(f"不支持的历史会话智能体类型：{agent}")

    total_turns = len(turns)
    # 智能裁剪：若超过 max_turns，保留前 2 条（原始任务目标）+ 最近 (max_turns - 2) 条最新进展
    if total_turns > max_turns and max_turns >= 4:
        selected = turns[:2] + [{"role": "system", "text": f"...（中间省略 {total_turns - max_turns} 条历史消息）...", "at": ""}] + turns[-(max_turns - 2):]
    else:
        selected = turns[-max_turns:] if max_turns > 0 else turns

    cleaned_turns: list[dict] = []
    acc_chars = 0
    truncated = False
    per_turn_cap = max(600, max_chars // max(1, len(selected)))
    for t in selected:
        txt = sanitize_text(t["text"])
        if len(txt) > per_turn_cap:
            txt = txt[:per_turn_cap] + "…（已按单轮上限截断）"
            truncated = True
        if acc_chars + len(txt) > max_chars:
            remain = max_chars - acc_chars
            if remain > 120:
                cleaned_turns.append({"role": t["role"], "text": txt[:remain] + "…（已达总长上限）", "at": t.get("at", "")})
            truncated = True
            break
        cleaned_turns.append({"role": t["role"], "text": txt, "at": t.get("at", "")})
        acc_chars += len(txt)

    return {
        "ok": bool(meta.get("source") or cleaned_turns),
        "meta": {
            "agent": ag,
            "source": meta.get("source", ""),
            "session_id": session_id,
            "title": sanitize_text(meta.get("title", "")),
            "workspace": meta.get("workspace", ""),
            "updated_at": meta.get("updated_at", ""),
            "total_turns": total_turns,
            "returned_turns": len(cleaned_turns),
            "truncated": truncated,
        },
        "turns": cleaned_turns,
        "formatted_context": format_context_pack(meta, cleaned_turns),
    }


def format_context_pack(meta: dict, turns: list[dict]) -> str:
    """生成可供新开临时会话引用的干净上下文文本块。"""
    lines = [
        "【跨智能体引用历史对话上下文 · 只读引用，不修改原对话】",
        f"- 来源智能体：{meta.get('agent', '')} ({meta.get('source', '')})",
        f"- 原对话 ID：{meta.get('session_id', '')}",
        f"- 原对话标题：{sanitize_text(meta.get('title', '')) or '(无标题)'}",
        f"- 原工作区：{meta.get('workspace', '') or '(未知)'}",
        f"- 最后更新：{meta.get('updated_at', '') or '(未知)'}",
        "--- 对话摘录 ---",
    ]
    role_map = {"user": "用户", "assistant": "助手", "system": "系统", "summary": "摘要"}
    for idx, t in enumerate(turns, 1):
        lines.append(f"[{idx}] {role_map.get(t['role'], t['role'])}：{t['text']}")
    lines.append("--- 引用结束 ---")
    return "\n".join(lines)


def cleanup_ephemeral_session(config: dict, agent: str, session_id: str | None) -> dict:
    """无痕销毁本次内核新开的临时会话记录，确保项目完成/追问结束后不留任何痕迹。"""
    ag = (agent or "").strip().lower()
    sid = (session_id or "").strip()
    if ag == "claude" and config.get("agents", {}).get("claude", {}).get("driver") == "claude-code":
        return dict(agent=ag, session_id=sid, cleaned=False, reason="native_no_session_persistence")
    if ag == "codex":
        return {"agent": ag, "session_id": sid, "cleaned": True, "method": "native_ephemeral_flag"}
    if not sid:
        return {"agent": ag, "session_id": "", "cleaned": False, "reason": "missing_session_id"}

    if ag in ("gemini", "claude"):
        if not re.fullmatch(r"[0-9a-fA-F\-]{8,64}", sid):
            return {"agent": ag, "session_id": sid, "cleaned": False, "reason": "invalid_agy_session_id"}
        agy_bin = discover_agy_binary(config.get("agents", {}).get(ag, {}))
        if not agy_bin:
            return {"agent": ag, "session_id": sid, "cleaned": False, "reason": "agy_not_found"}
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTIGRAVITY_", "CODEX_THREAD_"))}
        env.update(detect_system_proxy_env(env))
        try:
            proc = subprocess.run(
                [str(agy_bin), "conversations", "clean", "-y", sid],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=25,
                check=False,
                creationflags=NO_WINDOW_FLAGS,
            )
        except (OSError, subprocess.TimeoutExpired) as ex:
            return {"agent": ag, "session_id": sid, "cleaned": False, "method": "agy_conversations_clean", "error": str(ex)}
        # 核实磁盘上 CLI 与 App 两套目录中该临时会话文件均已彻底移除；
        # 实测 agy conversations clean 会删 conversations/<sid>.db 与索引，但会残留 antigravity-cli/brain/<sid> 日志目录，
        # 仅当官方 clean 返回 0 且 .db 已不存在时，严格校验边界后补清该 CLI 临时 brain 目录（绝不触碰桌面 App 目录）。
        cli_root = (Path.home() / ".gemini" / "antigravity-cli").resolve()
        app_root = (Path.home() / ".gemini" / "antigravity").resolve()
        cli_db_gone = (
            not (cli_root / "conversations" / f"{sid}.db").exists()
            and not (cli_root / "conversations" / f"{sid}.pb").exists()
        )
        brain_removed = False
        brain_error: str | None = None
        cli_brain_root = (cli_root / "brain").resolve()
        cli_brain_dir = cli_brain_root / sid
        if (
            proc.returncode == 0
            and cli_db_gone
            and cli_brain_dir.is_dir()
            and not cli_brain_dir.is_symlink()
            and not cli_brain_dir.is_junction()
            and cli_brain_dir.resolve().is_relative_to(cli_brain_root)
        ):
            for attempt in range(4):
                try:
                    shutil.rmtree(cli_brain_dir, ignore_errors=False)
                    brain_removed = True
                    brain_error = None
                    break
                except OSError as ex:
                    brain_error = str(ex)
                    if attempt < 3:
                        time.sleep(0.25 * (attempt + 1))

        db_gone = (
            cli_db_gone
            and not (app_root / "conversations" / f"{sid}.db").exists()
            and not (app_root / "conversations" / f"{sid}.pb").exists()
        )
        brain_gone = (
            not cli_brain_dir.exists()
            and not (app_root / "brain" / sid).exists()
        )
        return {
            "agent": ag,
            "session_id": sid,
            "cleaned": proc.returncode == 0 and db_gone and brain_gone and brain_error is None,
            "method": "agy_conversations_clean_and_cli_brain_prune" if brain_removed else "agy_conversations_clean",
            "exit_code": proc.returncode,
            "db_gone": db_gone,
            "brain_gone": brain_gone,
            "brain_error": brain_error,
            "detail": (proc.stdout or proc.stderr).strip()[:200],
        }

    if ag == "dsh":
        if not re.fullmatch(r"session-[0-9a-fA-F\-]{8,64}", sid):
            return {"agent": ag, "session_id": sid, "cleaned": False, "reason": "invalid_dsh_session_id"}
        dsh_home = discover_dsh_home(config)
        if not dsh_home:
            return {"agent": ag, "session_id": sid, "cleaned": False, "reason": "dsh_home_not_found"}
        removed: list[str] = []
        errors: list[str] = []
        sess_root = (dsh_home / "sessions").resolve()
        if sess_root.is_dir():
            for slug_dir in list(sess_root.iterdir()):
                if not slug_dir.is_dir() or slug_dir.is_symlink() or slug_dir.is_junction():
                    continue
                cand = slug_dir / sid
                if (
                    cand.is_dir()
                    and not cand.is_symlink()
                    and not cand.is_junction()
                    and cand.name == sid
                    and cand.resolve().is_relative_to(sess_root)
                ):
                    last_err: Exception | None = None
                    for attempt in range(4):
                        try:
                            shutil.rmtree(cand, ignore_errors=False)
                            removed.append(str(cand))
                            last_err = None
                            break
                        except OSError as ex:
                            last_err = ex
                            if attempt < 3:
                                time.sleep(0.25 * (attempt + 1))
                    if last_err is not None:
                        errors.append(f"rmtree({cand}): {last_err}")
        cache_root = (dsh_home / "storages" / "session_projcache" / "sessions").resolve()
        if cache_root.is_dir():
            cache_file = (cache_root / f"{sid}.json").resolve()
            if cache_file.is_file() and not cache_file.is_symlink() and cache_file.is_relative_to(cache_root):
                try:
                    cache_file.unlink(missing_ok=True)
                    removed.append(str(cache_file))
                except OSError as ex:
                    errors.append(f"unlink({cache_file}): {ex}")
        # 幂等核验：确认磁盘上已无任何残余目录或缓存文件
        still_exists = False
        if sess_root.is_dir():
            for slug_dir in sess_root.iterdir():
                if slug_dir.is_dir() and not slug_dir.is_symlink() and (slug_dir / sid).exists():
                    still_exists = True
                    break
        if cache_root.is_dir() and (cache_root / f"{sid}.json").exists():
            still_exists = True
        return {
            "agent": ag,
            "session_id": sid,
            "cleaned": (not errors) and (not still_exists),
            "already_absent": len(removed) == 0 and (not errors) and (not still_exists),
            "method": "dsh_targeted_session_delete",
            "removed": removed,
            "errors": errors or None,
        }

    return {"agent": ag, "session_id": sid, "cleaned": False, "reason": "unsupported_agent"}
