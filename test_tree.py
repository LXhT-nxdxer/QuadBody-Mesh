"""任务树的离线回归：在临时库用真实内核流转，不发起任何模型调用。"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest

import mesh
import mesh_store as store
from mesh_graph import examples, graph, read_dashboard
from mesh_web import Dashboard, page


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def nodes(m):
    return {n["id"]: n for n in m["nodes"]}


class ProjectCase(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name)
        self.db = self.ws / "进度 #1.sqlite3"
        self.mid = "DEV-01"

    def create(self, members=None, title="起草文档"):
        store.create_mission(
            self.db,
            self.mid,
            "不应出现在页面的目标原文",
            str(self.ws),
            "dsh",
            members or ["dsh", "gemini"],
            title=title,
        )

    def item(self, k, actor="gemini", deps=None, **kwargs):
        return store.create_work_item(
            self.db, self.mid, "dsh", actor, "核对 " + k, item_id=k, depends_on=deps, **kwargs
        )[1]

    def submit(self, item, usage=None, epoch=None):
        key = item["item_id"]
        if epoch is None:
            ok, epoch, _ = store.claim_work_item(self.db, key)
            self.assertTrue(ok)
        raw = dict(
            mission_id=self.mid,
            item_id=key,
            round_no=item["round_no"],
            epoch=epoch,
            executor=item["executor"],
            exit_code=0,
            status="done",
            evidence="不应出现在页面的证据",
        )
        status = store.admit_receipt(self.db, key, epoch, json.dumps(raw), usage=usage, elapsed=1.25)
        self.assertEqual(status, store.REVIEW)

    def review(self, k, d="accept"):
        return store.review_work_item(self.db, self.mid, k, "dsh", d, note="内部审查正文")

    def view(self):
        return read_dashboard(self.db, self.mid)["missions"][0]

    def test_demo_only_in_memory(self):
        result = examples()
        self.assertEqual(result["source"], "demo")
        m = result["missions"][0]
        self.assertEqual(
            [m["summary"][k] for k in ("total", "accepted", "pending", "running", "queued", "reworks")],
            [6, 3, 1, 1, 1, 1],
        )
        self.assertIn({"from": "w:c", "to": "w:e", "kind": "rework"}, m["edges"])
        self.assertEqual(nodes(m)["w:g"]["waiting"], ["w:f"])
        self.assertFalse(m["verified"])
        self.assertEqual(result["missions"][-1]["state"], "INCONSISTENT")
        self.assertTrue(result["missions"][2]["verified"])
        self.assertFalse(self.db.exists())

    def test_cli_no_setup_no_db(self):
        base = ["--db", str(self.db), "tree"]
        self.assertTrue(mesh.run_cli(base)[1]["missing"])
        rc, data = mesh.run_cli(base + ["--demo", "--mission", "DEMO-01"])
        self.assertEqual((rc, len(data["missions"])), (0, 1))
        self.assertEqual(mesh.run_cli(base + ["--mission", "NO"])[1]["error_code"], "TREE_UNAVAILABLE")
        self.assertEqual(mesh.run_cli(["console", "--demo", "--port", "-1"])[0], 2)
        self.assertFalse(self.db.exists())

    def test_distinct_missions_and_branching(self):
        self.create()
        self.item("a")
        self.item("b", actor="dsh")
        self.item("c", deps=["a", "b"])
        store.create_mission(self.db, "other", "another", str(self.ws), "gemini", ["dsh", "gemini"])
        self.assertEqual(len(read_dashboard(self.db)["missions"]), 2)
        m = self.view()
        self.assertEqual(len(m["edges"]), 4)
        self.assertEqual(sum(e["kind"] == "branch" for e in m["edges"]), 2)
        self.assertEqual(nodes(m)["w:c"]["waiting"], ["w:a", "w:b"])
        self.assertEqual(m["members"], ["dsh", "gemini"])
        self.assertEqual(m["summary"]["total"], 3)
        self.assertFalse(m["verified"])

    def test_running_review_accept_and_close(self):
        self.create()
        i = self.item("a", mode="edit", allow_paths=["src/a", "src/b"], model="local", effort="medium")
        ok, epoch, _ = store.claim_work_item(self.db, i["item_id"])
        self.assertTrue(ok)
        m = self.view()
        self.assertEqual(m["summary"]["running"], 1)
        self.assertEqual(m["leases"], 1)
        self.assertTrue(m["blocked"])
        self.submit(i, {"input_tokens": 3, "output_tokens": 4}, epoch)
        m = self.view()
        self.assertEqual(m["summary"]["pending"], 1)
        self.assertEqual(m["summary"]["accepted"], 0)
        self.assertEqual(nodes(m)["w:a"]["tokens"], 7)
        self.assertFalse(m["verified"])
        self.review("a")
        m = self.view()
        self.assertFalse(m["verified"])
        self.assertFalse(m["blocked"])
        self.assertEqual(m["summary"]["accepted"], 1)
        self.assertEqual(nodes(m)["w:a"]["reviewed"], "dsh")
        store.set_mission_state(self.db, self.mid, "dsh", "COMPLETED")
        m = self.view()
        self.assertTrue(m["verified"])
        self.assertEqual(m["state"], "COMPLETED")
        self.assertEqual(nodes(m)["end"]["state"], "COMPLETED")
        self.assertEqual(
            [x["kind"] for x in nodes(m)["w:a"]["events"]],
            ["ITEM_QUEUED", "ITEM_RUNNING", "READY_FOR_REVIEW", "ITEM_ACCEPTED"],
        )

    def test_two_reworks_topological_order_and_true_merge(self):
        self.create()
        cur = self.item("a")
        dep = self.item("b", "dsh", ["a"])
        for step in range(2):
            self.submit(cur)
            old = cur["item_id"]
            cur = self.review(old, "rework")["new_item"]
            m = self.view()
            dest = "w:" + cur["item_id"]
            self.assertEqual(m["summary"]["reworks"], step + 1)
            self.assertIn({"from": "w:" + old, "to": dest, "kind": "rework"}, m["edges"])
            self.assertEqual(nodes(m)["w:b"]["deps"], [dest])
            self.assertEqual(nodes(m)["w:b"]["waiting"], [dest])
            self.assertEqual(m["summary"]["total"], 2)
            self.assertEqual(m["summary"]["accepted"], 0)
            order = {n["id"]: p for p, n in enumerate(m["nodes"])}
            self.assertTrue(all(order[e["from"]] < order[e["to"]] for e in m["edges"]))
        self.submit(cur, {"total_tokens": 0})
        self.assertEqual(nodes(self.view())["w:b"]["waiting"], [])
        self.review(cur["item_id"])
        self.submit(dep)
        self.review("b")
        store.set_mission_state(self.db, self.mid, "dsh", "COMPLETED")
        m = self.view()
        self.assertTrue(m["verified"])
        self.assertEqual(
            [m["summary"][k] for k in ("accepted", "total", "known", "measured", "tokens")], [2, 2, 1, 4, 0]
        )

    def test_controller_transfer_and_cancelled_queue(self):
        self.create()
        self.item("a")
        store.transfer_controller(self.db, self.mid, "dsh", "gemini")
        m = self.view()
        self.assertEqual(m["owner"], "gemini")
        self.assertEqual(nodes(m)["root"]["actor"], "dsh")
        self.assertEqual([n["actor"] for n in m["nodes"] if n["type"] == "handoff"], ["gemini"])
        self.assertEqual(nodes(m)["w:a"]["state"], "CANCELLED")
        self.assertEqual(m["summary"]["total"], 0)

    def test_pause_resume_and_cancellation(self):
        self.create()
        self.item("q")
        store.set_mission_state(self.db, self.mid, "dsh", "PAUSED")
        self.assertEqual(self.view()["state"], "PAUSED")
        store.set_mission_state(self.db, self.mid, "dsh", "ACTIVE")
        store.set_mission_state(self.db, self.mid, "dsh", "CANCELLED")
        m = self.view()
        self.assertEqual(m["summary"]["accepted"], 0)
        self.assertEqual(m["summary"]["total"], 0)
        self.assertFalse(m["verified"])

    def test_gate_is_not_progress(self):
        self.create(["dsh", "gemini", "codex"])
        m = self.view()
        self.assertEqual(m["gate"], "TRIAGE_REQUIRED")
        self.assertTrue(m["blocked"])
        self.assertEqual(m["summary"]["needs"], 1)
        self.assertEqual(m["summary"]["total"], 0)

    def test_call_linkage_history_and_tokens(self):
        self.create()
        m = store.get_mission_status(self.db, self.mid)["mission"]
        store.record_consult(self.db, self.mid, "dsh", "gemini", "隐藏的问题", "隐藏的回复")
        with store.track_call(self.db, m, "consult", "gemini") as call:
            self.assertTrue(self.view()["blocked"])
            self.assertEqual(self.view()["summary"]["running"], 1)
            store.record_consult(
                self.db, self.mid, "dsh", "gemini", "隐藏的新问题", meta={"mesh_call_id": call["call_id"]}
            )
            call["result"] = SimpleNamespace(ok=True, outside_files=[], elapsed=1.5, usage={"totalTokens": 0})
        m = self.view()
        self.assertEqual(m["summary"]["calls"], 2)
        self.assertEqual(m["summary"]["known"], 1)
        self.assertEqual(m["summary"]["measured"], 2)
        self.assertEqual(m["summary"]["total"], 0)
        self.assertNotIn("隐藏的", str(m))
        self.assertEqual(
            [nodes(m)[e["node"]]["state"] for e in m["timeline"] if e["kind"] == "CONSULT"],
            ["RECORDED", "DONE"],
        )
        store.set_mission_state(self.db, self.mid, "dsh", "COMPLETED")
        self.assertTrue(self.view()["verified"])

    def test_old_database_no_schema_changes_or_sidecars(self):
        self.create()
        self.item("old")
        with closing(sqlite3.connect(self.db)) as c:
            c.execute("DROP TABLE mesh_calls")
            c.execute("UPDATE missions SET state='COMPLETED'")
            c.commit()
        orig = digest(self.db)
        before = set(self.ws.iterdir())
        m = self.view()
        self.assertEqual(m["state"], "INCONSISTENT")
        self.assertEqual(digest(self.db), orig)
        self.assertEqual(set(self.ws.iterdir()), before)
        self.assertTrue(m["blocked"])
        self.assertFalse(m["verified"])

    def test_live_wal_reads_commits_not_pending_rows(self):
        self.create()
        with closing(sqlite3.connect(self.db)) as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA wal_autocheckpoint=0")
            c.execute("UPDATE missions SET title='已写入'")
            c.commit()
            self.assertGreater(Path(str(self.db) + "-wal").stat().st_size, 0)
            c.execute("UPDATE missions SET title='尚未提交'")
            self.assertEqual(self.view()["title"], "已写入")
            c.commit()
            self.assertEqual(self.view()["title"], "尚未提交")

    def test_completed_without_acceptance_event_not_a_pass(self):
        self.create()
        self.submit(self.item("untrusted"))
        self.review("untrusted")
        store.set_mission_state(self.db, self.mid, "dsh", "COMPLETED")
        with closing(sqlite3.connect(self.db)) as c:
            c.execute("DELETE FROM events WHERE event_type='ITEM_ACCEPTED'")
            c.commit()
        m = self.view()
        self.assertEqual(m["state"], "INCONSISTENT")
        self.assertEqual(nodes(m)["w:untrusted"]["state"], "UNVERIFIED")
        self.assertEqual(m["summary"]["accepted"], 0)
        self.assertFalse(m["verified"])

    def test_broken_relation_is_not_fabricated(self):
        m = dict(mission_id="bad", state="COMPLETED", controller="dsh")
        d = dict(created_ns=10**12, executor="gemini", state="ACCEPTED")
        rows = [
            dict(d, item_id="a", depends_on=["b"]),
            dict(d, item_id="b", depends_on=["a"]),
            dict(d, item_id="lost", depends_on=["missing"]),
            dict(d, item_id="z", rework_count=1),
            dict(d, item_id="orphan", state="REWORK_REQUESTED"),
        ]
        ev = [dict(event_type="ITEM_ACCEPTED", item_id=x["item_id"]) for x in rows]
        ev.extend(
            [
                dict(event_type="ITEM_REWORK_CREATED", detail_json={"new_item_id": "z"}),
                dict(event_type="MISSION_COMPLETED"),
            ]
        )
        result = graph(m, rows, ev, [], [])
        self.assertFalse(result["verified"])
        self.assertEqual(result["summary"]["accepted"], 0)
        self.assertEqual(result["summary"]["total"], 5)
        self.assertFalse(any(e["kind"] == "rework" or e["to"] in ("w:z", "w:lost") for e in result["edges"]))
        self.assertTrue(any("环" in msg for msg in result["warnings"]))

    def test_projection_does_not_expose_config_workspace_evidence_or_secrets(self):
        self.create(title="验收 user@example.org token=demo-canary C:\\private\\notes.txt")
        self.submit(self.item("work", model="demo", effort="high"))
        self.review("work")
        m = self.view()
        for hidden in ["private", str(self.ws), "demo-canary", "example.org", "不应出现在页面", "内部审查正文"]:
            self.assertNotIn(hidden, json.dumps(m, ensure_ascii=False))
        self.assertEqual(nodes(m)["w:work"]["effort"], "high")
        self.assertIsNone(nodes(m)["w:work"]["tokens"])

    def test_no_migration_on_empty_or_non_mesh_db(self):
        with closing(sqlite3.connect(self.db)) as c:
            c.execute("CREATE TABLE unrelated (val TEXT)")
        orig = digest(self.db)
        self.assertEqual(read_dashboard(self.db)["missions"], [])
        self.assertEqual(digest(self.db), orig)


@contextmanager
def serving(path, **opts):
    with Dashboard(path, **opts) as http:
        worker = threading.Thread(target=http.serve_forever, args=(0.025,), daemon=True)
        worker.start()
        try:
            yield http
        finally:
            http.shutdown()
            worker.join(timeout=3)


def call(http, path="/api/tree", verb="GET", **headers):
    with closing(HTTPConnection("127.0.0.1", http.server_port, timeout=3)) as conn:
        conn.request(verb, path, headers=headers)
        response = conn.getresponse()
        return response.status, response.read(), response.headers


class WebCase(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "sample.db"

    def test_local_only_no_write_actions(self):
        with serving(self.db, demo=True) as http:
            self.assertEqual(http.server_address[0], "127.0.0.1")
            ok, body, headers = call(http, "/")
            self.assertEqual(ok, 200)
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
            self.assertIn(http.view.key.encode(), body)
            self.assertNotIn(b"__QB_VIEW_TOKEN__", body)
            self.assertNotIn(http.view.key.encode(), page())
            self.assertEqual(call(http)[0], 403)
            self.assertEqual(call(http, "/", Host="example.invalid")[0], 403)
            self.assertEqual(call(http, "/", Origin="null")[0], 403)
            self.assertEqual(call(http, "/", **{"Sec-Fetch-Site": "cross-site"})[0], 403)
            self.assertEqual(call(http, "/config.json")[0], 404)
            self.assertEqual(call(http, "/mesh.sqlite3")[0], 404)
            for meth in ("POST", "DELETE", "PUT", "PATCH", "OPTIONS"):
                self.assertEqual(call(http, verb=meth)[0], 405)
        self.assertFalse(self.db.exists())

    def test_etag_and_live_update(self):
        with serving(self.db) as http:
            h = {"X-QuadBody-View": http.view.key}
            ok, data, hdr = call(http, **h)
            self.assertEqual(ok, 200)
            self.assertTrue(json.loads(data)["missing"])
            h["If-None-Match"] = hdr["ETag"]
            self.assertEqual(call(http, **h)[0], 304)
            store.create_mission(self.db, "LIVE", "只读", self.tmp.name, "dsh", ["dsh", "gemini"])
            ok, data, new = call(http, **h)
            self.assertEqual(ok, 200)
            self.assertNotEqual(new["ETag"], hdr["ETag"])
            self.assertEqual(json.loads(data)["missions"][0]["id"], "LIVE")
            self.assertEqual(call(http, **h, Origin="https://example.invalid")[0], 403)
            self.assertEqual(call(http, verb="HEAD", **h)[1], b"")

    def test_watch_returns_on_change_without_locking_writer(self):
        # 先等观察请求完成一次相同版本的读取，再由另一连接提交。不能用固定延时猜顺序。
        store.create_mission(self.db, "WATCH", "联调", self.tmp.name, "dsh", ["dsh", "gemini"])
        with serving(self.db) as http:
            headers = {"X-QuadBody-View": http.view.key}
            tag = call(http, **headers)[2]["ETag"]
            headers.update({"If-None-Match": tag, "X-QuadBody-Watch": "1"})
            ready = threading.Event()
            original = http.view.payload

            def observed(*, watching=False):
                result = original(watching=watching)
                if watching and result[1] == tag:
                    ready.set()
                return result

            http.view.payload = observed
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(call, http, **headers)
                self.assertTrue(ready.wait(2))
                self.assertFalse(pending.done())
                store.create_work_item(self.db, "WATCH", "dsh", "gemini", "新分支", item_id="branch")
                code, body, updated = pending.result(timeout=3)
            self.assertEqual(code, 200)
            self.assertNotEqual(tag, updated["ETag"])
            self.assertEqual(nodes(json.loads(body)["missions"][0])["w:branch"]["state"], "QUEUED")

    def test_watch_idle_response_and_read_only(self):
        store.create_mission(self.db, "QUIET", "空闲", self.tmp.name, "dsh", ["dsh", "gemini"])
        before = digest(self.db)
        with serving(self.db) as http:
            headers = {"X-QuadBody-View": http.view.key}
            tag = call(http, **headers)[2]["ETag"]
            headers.update({"If-None-Match": tag, "X-QuadBody-Watch": "1"})
            code, body, updated = call(http, **headers)
            self.assertEqual((code, body, updated["ETag"]), (304, b"", tag))
        self.assertEqual(digest(self.db), before)

    def test_watch_obeys_access_checks_and_demo_stays_offline(self):
        with serving(self.db, demo=True) as http:
            key = {"X-QuadBody-View": http.view.key}
            tag = call(http, **key)[2]["ETag"]
            watch = {"X-QuadBody-Watch": "1", "If-None-Match": tag}
            self.assertEqual(call(http, **watch)[0], 403)
            self.assertEqual(call(http, Origin="null", **key, **watch)[0], 403)
            self.assertEqual(call(http, verb="HEAD", **key, **watch)[0], 304)
            self.assertEqual(call(http, **key, **watch)[0], 304)
        self.assertFalse(self.db.exists())

    def test_invalid_database_no_paths_in_error(self):
        self.db.write_bytes(b"invalid" * 100)
        with serving(self.db) as http:
            code, body, _ = call(http, **{"X-QuadBody-View": http.view.key})
            self.assertEqual(code, 503)
            self.assertNotIn(self.db.name.encode(), body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
