"""仅用合成数字检验异常提醒；不访问 DSH、不查询账单。"""
from decimal import Decimal
import unittest

from studio import dsh_anomaly as detector


class AnomalyTests(unittest.TestCase):
    def history(self):
        state, event = detector.observe(None, now=0, total='0')
        self.assertIsNone(event)
        for i in range(1, 13):
            state, event = detector.observe(state, now=i*300, total=str(Decimal(i)/100))
            self.assertIsNone(event)
        self.assertEqual('ready', state['status'])
        return state

    def test_abnormal_relative_spike(self):
        state = self.history()
        state, event = detector.observe(state, now=3900, total='0.22')
        self.assertIsNotNone(event)
        self.assertEqual('0.10', event['estimatedWindow'])
        self.assertEqual('0.01', event['baselineMedian'])
        self.assertEqual(12, len(state['baseline']))  # 异常不会污染正常基线

    def test_no_alert_with_insufficient_or_zero_baseline(self):
        state, _ = detector.observe(None, now=0, total='0')
        for i in range(1, 13):
            state, event = detector.observe(state, now=i*300, total='0')
            self.assertIsNone(event)
        state, event = detector.observe(state, now=3900, total='1')
        self.assertIsNone(event)
        self.assertEqual('observing', state['status'])

    def test_normal_drift_does_not_trigger(self):
        state = self.history()
        state, event = detector.observe(state, now=3900, total='0.14')
        self.assertIsNone(event)
        self.assertEqual('ready', state['status'])

    def test_missing_intervals_reset_observation(self):
        state = self.history()
        state, event = detector.observe(state, now=4801, total='4')
        self.assertIsNone(event)
        self.assertEqual([], state['baseline'])
        self.assertEqual('observing', state['status'])

    def test_invalid_or_decreasing_inputs_rejected(self):
        state = self.history()
        for now, total in [(3601, 'NaN'), (3599, '0.15'), (3900, '-1'), (3900, '0.1')]:
            with self.subTest(now=now, total=total), self.assertRaises(detector.AnomalyDataError):
                detector.observe(state, now=now, total=total)

    def test_slow_sample_is_normalized(self):
        state, _ = detector.observe(None, now=0, total='0')
        state, event = detector.observe(state, now=330, total='0.11')
        self.assertIsNone(event)
        self.assertEqual(Decimal('0.10'), Decimal(state['baseline'][0]))


if __name__ == '__main__':
    unittest.main()
