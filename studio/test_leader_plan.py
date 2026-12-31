"""首脑规划试点：使用临时数据库和合成客户端，不触发真实模型。"""
import json
import uuid
import unittest
from unittest import mock
import threading

import adapters
from studio.test_engine import EngineTest


class LeaderPlanTest(EngineTest):
    def launch(self, answer, review=None):
        # 仅在本机假适配器测试中模拟已验证权限能力，不对实际客户端作此声明。
        patcher = mock.patch('studio.engine.capabilities.negotiate', return_value={'supported': True})
        patcher.start()
        self.addCleanup(patcher.stop)
        def invoke(req):
            if '请独立审查上面的意见' in req.prompt:
                return adapters.InvokeResult(True, answer, 0, 'plan', .1)
            if '请独立核对上面各执行结果' in req.prompt:
                return adapters.InvokeResult(True, review or json.dumps(
                    {'decision': 'accept', 'reason': '合成测试核对通过'}, ensure_ascii=False), 0, 'review', .1)
            return adapters.InvokeResult(True, '合成参考或执行结果', 0, 'fixture', .1)
        self.invoke = invoke
        draft = self.draft('codex', 'dsh')
        draft['flow'] = 'leader_plan'
        ref = self.e.command('create', draft, uuid.uuid4().hex)
        self.assertEqual(self.calls, [])
        return self.wait(self.act(ref, 'approve'))

    def test_real_leader_plan_selects_only_allowed_member(self):
        answer = json.dumps({'reason': 'DSH 独立核查', 'tasks': [
            {'member': 'dsh', 'brief': '只读检查项目说明'}]}, ensure_ascii=False)
        task = self.launch(answer)
        self.assertEqual([x[0] for x in self.calls], ['dsh', 'codex', 'dsh', 'codex'])
        self.assertTrue(all(x[2].mode == 'read-only' for x in self.calls))
        self.assertEqual([x['state'] for x in task['items']],
                         ['ACCEPTED', 'ACCEPTED', 'ACCEPTED', 'ACCEPTED'])
        self.assertIn('首脑派单', task['items'][-2]['title'])
        self.assertEqual(task['state'], 'COMPLETED')
        self.assertFalse(task['canComplete'])
        self.assertIn('合成参考或执行结果', self.calls[1][2].prompt)

    def test_unapproved_member_stops_without_execution(self):
        answer = json.dumps({'reason': '越界', 'tasks': [
            {'member': 'gemini', 'brief': '越界任务'}]}, ensure_ascii=False)
        task = self.launch(answer)
        self.assertEqual([x[0] for x in self.calls], ['dsh', 'codex'])
        self.assertEqual(task['state'], 'PAUSED')
        self.assertIn('未继续派发', task['warning'])
        self.assertEqual(len(task['items']), 2)
        self.assertTrue(all(x['state'] == 'READY_FOR_REVIEW' for x in task['items']))

    def test_leader_review_rejects_and_keeps_results(self):
        answer = json.dumps({'reason': '核查', 'tasks': [
            {'member': 'dsh', 'brief': '只读检查项目说明'}]}, ensure_ascii=False)
        review = json.dumps({'decision': 'check', 'reason': '证据不足'}, ensure_ascii=False)
        task = self.launch(answer, review)
        self.assertEqual(task['state'], 'PAUSED')
        self.assertIn('请核查', task['warning'])
        self.assertEqual([x['state'] for x in task['items']],
                         ['ACCEPTED', 'ACCEPTED', 'READY_FOR_REVIEW', 'READY_FOR_REVIEW'])

    def test_real_configuration_fails_closed(self):
        draft = dict(self.draft('codex', 'dsh'), flow='leader_plan', leaderMode='full')
        self.rejected('UNSUPPORTED_CONFIGURATION', self.e.command, 'create', draft, 'no-call')
        self.assertEqual(self.e.tasks(), [])
        self.assertEqual(self.calls, [])
        self.assertFalse(self.db.exists())

    def test_capability_is_rechecked_before_running(self):
        draft = dict(self.draft('codex', 'dsh'), flow='leader_plan', leaderMode='full')
        with mock.patch('studio.engine.capabilities.negotiate', return_value={'supported': True}):
            ref = self.e.command('create', draft, 'created')
        self.rejected('UNSUPPORTED_CONFIGURATION', self.act, ref, 'approve')
        self.assertEqual(self.calls, [])
        self.assertEqual(self.task(ref)['state'], 'PENDING_APPROVAL')

    def test_demo_flow_explicitly_marks_synthetic_results(self):
        with mock.patch('studio.engine._DEMO_SECONDS', .02):
            demo = self.open(db=self.home / 'demo.sqlite3', demo=True)
            ref = demo.command('create', dict(self.draft('codex', 'dsh'), flow='leader_plan'), 'demo')
            demo.command('approve', {'id': ref['id']}, 'demo-approve', ref['version'])
            import time
            until = time.monotonic() + 4
            while demo.busy() and time.monotonic() < until:
                time.sleep(.01)
            task = demo.tasks()[0]
        self.assertEqual(task['state'], 'COMPLETED')
        self.assertTrue(any('演练模拟' in item['result'] for item in task['items']))
        self.assertEqual(self.calls, [])

    def test_pause_keeps_running_advice_and_resume_restarts_planning(self):
        began, release = threading.Event(), threading.Event()
        def invoke(req):
            if req.target == 'dsh' and not began.is_set():
                began.set()
                self.assertTrue(release.wait(3))
            if '请独立审查上面的意见' in req.prompt:
                text = json.dumps({'reason': '复核', 'tasks': [{'member': 'dsh', 'brief': '只读复核'}]}, ensure_ascii=False)
            elif '请独立核对上面各执行结果' in req.prompt:
                text = json.dumps({'decision': 'accept', 'reason': '结果完整'}, ensure_ascii=False)
            else:
                text = '合成只读报告'
            return adapters.InvokeResult(True, text, 0, 'fixture', .1)
        self.invoke = invoke
        with mock.patch('studio.engine.capabilities.negotiate', return_value={'supported': True}):
            ref = self.e.command('create', dict(self.draft('codex', 'dsh'), flow='leader_plan'), 'pause-create')
            self.act(ref, 'approve')
            self.assertTrue(began.wait(3))
            running = self.task(ref)
            self.act(running, 'pause')
            release.set()
            paused = self.wait(ref)
            self.assertEqual(paused['state'], 'PAUSED')
            self.assertEqual([c[0] for c in self.calls], ['dsh'])
            done = self.wait(self.act(paused, 'resume'))
            self.assertEqual(done['state'], 'COMPLETED')
            self.assertEqual([c[0] for c in self.calls], ['dsh', 'codex', 'dsh', 'codex'])

    def test_restart_with_recorded_plan_does_not_recall_leader(self):
        def invoke(req):
            if '请独立审查上面的意见' in req.prompt:
                text = json.dumps({'reason': '计划', 'tasks': [{'member': 'dsh', 'brief': '只读复核'}]}, ensure_ascii=False)
            elif '请独立核对上面各执行结果' in req.prompt:
                text = json.dumps({'decision': 'accept', 'reason': '结果完整'}, ensure_ascii=False)
            else:
                text = '合成只读报告'
            return adapters.InvokeResult(True, text, 0, 'fixture', .1)
        self.invoke = invoke
        advance = self.e._advance_leader_plan
        def interrupt_after_plan(mid):
            tasks = self.e.tasks()
            if any(i['title'] == '首脑制定计划' and i['state'] == 'READY_FOR_REVIEW'
                   for t in tasks for i in t['items']):
                return
            advance(mid)
        self.e._advance_leader_plan = interrupt_after_plan
        with mock.patch('studio.engine.capabilities.negotiate', return_value={'supported': True}):
            ref = self.e.command('create', dict(self.draft('codex', 'dsh'), flow='leader_plan'), 'restart-create')
            waiting = self.wait(self.act(ref, 'approve'))
            self.assertEqual([c[0] for c in self.calls], ['dsh', 'codex'])
            self.assertEqual(waiting['state'], 'ACTIVE')
            self.e.close()
            self.e = self.open()
            resumed = self.task(ref)
            self.assertEqual(resumed['state'], 'PAUSED')
            self.assertEqual([c[0] for c in self.calls], ['dsh', 'codex'])
            done = self.wait(self.act(resumed, 'resume'))
            self.assertEqual(done['state'], 'COMPLETED')
            self.assertEqual([c[0] for c in self.calls], ['dsh', 'codex', 'dsh', 'codex'])

    def test_malformed_plan_stops_and_write_mode_rejected(self):
        self.rejected('UNSUPPORTED_FLOW', self.e.command, 'create',
                      dict(self.draft('codex', edit=True), flow='leader_plan'), 'bad')
        task = self.launch('这不是可验证的 JSON 计划')
        self.assertEqual(task['state'], 'PAUSED')
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(task['items']), 2)


if __name__ == '__main__':
    unittest.main()
