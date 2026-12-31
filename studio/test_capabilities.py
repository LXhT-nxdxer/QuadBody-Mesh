"""只读能力声明测试；不启动任何客户端。"""
import unittest
from unittest.mock import patch

from studio import capabilities as c


class CapabilitiesTest(unittest.TestCase):
    def fail_code(self, code, **kwargs):
        with self.assertRaises(c.CapabilityError) as caught:
            c.negotiate(**kwargs)
        self.assertEqual(caught.exception.code, code)
        return str(caught.exception)

    def test_legacy_modes_are_not_new_modes(self):
        for name in c.MEMBERS:
            d = c.describe(name)
            self.assertEqual(d['legacyModes'], ['read-only', 'edit'])
            self.assertEqual(d['leaderApprovalModes'], list(c.LEADER_MODES) if name == 'codex' else [])
            self.assertEqual(d['workerFullAccess'], name == 'codex')
            self.assertEqual(d['approvalRelay'], name == 'codex')
            self.assertFalse(d['runtimeInterception'])
            self.assertTrue(d['reasons'])
            self.assertTrue(d['cliIndications'])
        self.assertIn('不是系统级', c.describe('gemini')['reasons'][0])

    def test_leader_modes_with_zero_workers(self):
        for leader in c.MEMBERS:
            for mode in c.LEADER_MODES:
                with self.subTest(leader=leader, mode=mode):
                    if leader == 'codex':
                        self.assertTrue(c.negotiate(leader=leader, workers=[], leader_mode=mode)['supported'])
                        continue
                    text = self.fail_code('UNSUPPORTED_CONFIGURATION', leader=leader, workers=[], leader_mode=mode)
                    self.assertIn('首脑', text)

    def test_all_worker_pairs_fail_explicitly_without_silent_downgrade(self):
        for leader in c.MEMBERS:
            for worker in c.MEMBERS:
                if leader == worker:
                    continue
                for mode in c.LEADER_MODES:
                    text = self.fail_code('UNSUPPORTED_CONFIGURATION', leader=leader, workers=[worker], leader_mode=mode)
                    self.assertEqual(worker in text, worker != 'codex')
                    self.assertEqual('完全权限' in text, worker != 'codex')
                    self.assertEqual('转交通道' in text, leader != 'codex' and mode != 'full')

    def test_bad_names_modes_and_types_fail(self):
        self.fail_code('UNKNOWN_MEMBER', leader='dot', workers=[], leader_mode='full')
        self.fail_code('INVALID_MODE', leader='codex', workers=[], leader_mode='never')
        self.fail_code('INVALID_MEMBERS', leader='codex', workers=(), leader_mode='full')
        self.fail_code('UNKNOWN_MEMBER', leader='codex', workers=['dot'], leader_mode='full')
        self.fail_code('UNKNOWN_MEMBER', leader='codex', workers=[None], leader_mode='full')
        self.fail_code('INVALID_MEMBERS', leader='codex', workers=['codex'], leader_mode='full')
        self.fail_code('INVALID_MEMBERS', leader='codex', workers=['dsh', 'dsh'], leader_mode='full')
        with self.assertRaises(c.CapabilityError):
            c.describe(None)

    def test_public_result_cannot_mutate_internal_state(self):
        d = c.describe('codex')
        d['leaderApprovalModes'].append('full')
        d['legacyModes'].clear()
        d['workerFullAccess'] = False
        self.assertEqual(c.describe('codex')['leaderApprovalModes'], ['request', 'assist', 'full'])
        self.assertEqual(c.describe('codex')['legacyModes'], ['read-only', 'edit'])
        self.assertTrue(c.describe('codex')['workerFullAccess'])

    def test_future_supported_path_requires_every_capability(self):
        original = c._CAPABILITIES
        leader = c.Capability('test', (), ('request',), False, True, False, (), ())
        worker = c.Capability('test', (), (), True, False, False, (), ())
        table = dict(original, codex=leader, dsh=worker)
        with patch.object(c, '_CAPABILITIES', table):
            result = c.negotiate(leader='codex', workers=['dsh'], leader_mode='request')
            self.assertEqual(result['workers'], ['dsh'])
            self.assertFalse(result['runtimeInterception'])
            self.fail_code('UNSUPPORTED_CONFIGURATION', leader='codex', workers=['dsh'], leader_mode='full')
            table['codex'] = c.Capability('test', (), ('request',), False, False, False, (), ())
            self.fail_code('UNSUPPORTED_CONFIGURATION', leader='codex', workers=['dsh'], leader_mode='request')


if __name__ == '__main__':
    unittest.main()
