"""纯内存阈值测试，不查询账户、不调模型、不发消息。"""
import unittest
from studio import dsh_spend_guard as guard


class SpendGuardTests(unittest.TestCase):
    def test_from_now_and_exact_ten(self):
        state = guard.begin('account-a', '28.25', fresh=True)
        state, event = guard.observe(state, source_id='account-a', total='38.249', fresh=True)
        self.assertEqual('continue', event)
        state, event = guard.observe(state, source_id='account-a', total='38.25', fresh=True)
        self.assertEqual('alert', event)
        self.assertTrue(state.paused)
        state, event = guard.observe(state, source_id='account-a', total='38.26', fresh=True)
        self.assertEqual('paused', event)

    def test_acknowledge_requires_user_and_next_ten(self):
        state = guard.begin('account', '100', fresh=True)
        state, _ = guard.observe(state, source_id='account', total='110', fresh=True)
        with self.assertRaises(guard.SpendGuardError):
            guard.acknowledge(state, user_confirmed=False)
        state = guard.acknowledge(state, user_confirmed=True)
        state, event = guard.observe(state, source_id='account', total='119.99', fresh=True)
        self.assertEqual('continue', event)
        state, event = guard.observe(state, source_id='account', total='120', fresh=True)
        self.assertEqual('alert', event)

    def test_jump_across_multiple_thresholds(self):
        state = guard.begin('account', '5', fresh=True)
        state, event = guard.observe(state, source_id='account', total='36', fresh=True)
        self.assertEqual('alert', event)
        state = guard.acknowledge(state, user_confirmed=True)
        self.assertEqual('40', str(state.next_threshold))

    def test_stale_changed_counter_or_account_fail_closed(self):
        with self.assertRaises(guard.SpendGuardError):
            guard.begin('account', '1', fresh=False)
        state = guard.begin('account', '5', fresh=True)
        for kwargs in [dict(source_id='account', total='5', fresh=False),
                       dict(source_id='other', total='6', fresh=True),
                       dict(source_id='account', total='4', fresh=True)]:
            with self.subTest(kwargs=kwargs), self.assertRaises(guard.SpendGuardError):
                guard.observe(state, **kwargs)

    def test_invalid_values_fail_closed(self):
        for value in ('NaN', 'Infinity', '-1', 'a', '', '1e999', '9' * 41):
            with self.subTest(value=value), self.assertRaises(guard.SpendGuardError):
                guard.begin('account', value, fresh=True)


if __name__ == '__main__':
    unittest.main()
