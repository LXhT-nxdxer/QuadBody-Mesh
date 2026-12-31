"""消费保护与任务引擎的隔离集成验证；不调用实际模型。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from studio import engine, dsh_budget_watch
from studio.test_engine import _config, _ok


class BudgetGateTest(unittest.TestCase):
    def test_paused_budget_stops_new_dsh_and_resume_requires_explicit_action(self):
        with TemporaryDirectory() as folder:
            home = Path(folder)
            project = home / 'project'
            project.mkdir()
            state = home / 'budget.json'
            calls = []
            def factory(name, cfg, cfg_dir):
                def invoke(req):
                    calls.append(name)
                    return _ok(req)
                return Mock(invoke=invoke)
            guard = dict(version=1, paused=True, reason='estimated_threshold', heartbeat=time.time())
            dsh_budget_watch.atomic_json(state, guard)
            cfg = _config()
            service = engine.Engine(home / 'db.sqlite3', cfg, home, state_dir=home, adapter_factory=factory)
            try:
                with patch.dict('os.environ', {'QUADBODY_DSH_BUDGET_STATE': str(state)}):
                    draft = dict(title='测试', goal='检查文件', criteria='核实', workspace=str(project),
                                 mode='read-only', allow=[], controller='dsh',
                                 members=[dict(id='dsh', role='检查', model='dsh-test', effort='low')])
                    ref = service.command('create', draft, uuid4().hex)
                    task = service.tasks()[0]
                    service.command('approve', {'id': ref['id']}, uuid4().hex, task['version'])
                    end = time.monotonic() + 4
                    while time.monotonic() < end:
                        task = service.tasks()[0]
                        if task['state'] == 'PAUSED':
                            break
                        time.sleep(.02)
                    self.assertEqual('PAUSED', task['state'])
                    self.assertIn('DSH_BUDGET_PAUSED', task['warning'])
                    self.assertEqual([], calls)
                    guard.update(paused=False, reason='', heartbeat=time.time())
                    dsh_budget_watch.atomic_json(state, guard)
                    # 解除预算暂停不自动恢复任务，用户仍需明确继续。
                    time.sleep(.1)
                    self.assertEqual([], calls)
                    service.command('resume', {'id': ref['id']}, uuid4().hex, task['version'])
                    end = time.monotonic() + 4
                    while time.monotonic() < end and not calls:
                        time.sleep(.02)
                    self.assertEqual(['dsh'], calls)
            finally:
                service.close()


if __name__ == '__main__':
    unittest.main()
