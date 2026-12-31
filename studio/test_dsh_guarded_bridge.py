"""守护桥接只用模拟进程验证，不产生模型调用。"""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from studio import dsh_guarded_bridge


class GuardedBridgeTests(unittest.TestCase):
    def test_missing_state_denies_before_starting_bridge(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            argv = ['guarded', '--state', str(root / 'missing'), '--workspace', str(root), '--task-file', str(root / 'task')]
            with patch('sys.argv', argv), patch('subprocess.run') as run:
                self.assertEqual(2, dsh_guarded_bridge.main())
                run.assert_not_called()

    def test_healthy_state_forwards_once(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            bridge = root / '.agents' / 'skills' / 'agent-bridge' / 'bridge.py'
            bridge.parent.mkdir(parents=True)
            bridge.write_text('# fake', encoding='utf8')
            state = root / 'state.json'
            state.write_text(json.dumps(dict(version=1, paused=False, heartbeat=time.time(), reason='')), encoding='utf8')
            argv = ['guarded', '--state', str(state), '--workspace', str(root), '--task-file', str(root / 'task')]
            with patch.dict(os.environ, {'USERPROFILE': str(root)}), patch('sys.argv', argv), patch('subprocess.run') as run:
                run.return_value.returncode = 0
                self.assertEqual(0, dsh_guarded_bridge.main())
                run.assert_called_once()
                cmd = run.call_args.args[0]
                self.assertIn('--from', cmd)
                self.assertIn('codex', cmd)
                self.assertIn('--task-file', cmd)


if __name__ == '__main__':
    unittest.main()
