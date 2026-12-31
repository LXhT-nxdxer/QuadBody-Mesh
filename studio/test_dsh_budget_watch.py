"""使用临时账本和模拟时间，不能访问真实账号。"""
from datetime import datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from studio import dsh_budget_watch as watch
from studio import dsh_anomaly as anomaly


class BudgetWatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ledger = self.root / 'ledger.json'
        self.state = self.root / 'state.json'
        self.now = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
        self.today = self.now.date()

    def write(self, usage, balance=50, *, date=None, history=None):
        date = date or self.today
        self.ledger.write_text(json.dumps(dict(date=date.isoformat(), todayUsage=usage,
                                                lastBalance=balance, lastCurrency='CNY',
                                                history=history or {})), encoding='utf8')
        os.utime(self.ledger, (self.now.timestamp(), self.now.timestamp()))
        return watch.read_ledger(self.ledger, self.now.timestamp())

    def test_baseline_threshold_and_confirmation(self):
        state = watch.begin(self.write('5.30'), self.now.timestamp())
        state, crossed = watch.advance(state, self.write('15.29', '40.01'), self.now.timestamp())
        self.assertFalse(crossed)
        state, crossed = watch.advance(state, self.write('15.30', '40.00'), self.now.timestamp())
        self.assertTrue(crossed)
        watch.atomic_json(self.state, state)
        self.assertFalse(watch.gate(self.state, self.now.timestamp())[0])
        with self.assertRaises(watch.BudgetUnavailable):
            watch.acknowledge(state, approved=False)
        state = watch.acknowledge(state, approved=True)
        self.assertEqual('20', state['next_threshold'])
        watch.atomic_json(self.state, state)
        self.assertTrue(watch.gate(self.state, self.now.timestamp())[0])

    def test_cross_midnight(self):
        state = watch.begin(self.write(5), self.now.timestamp())
        self.now += timedelta(days=1)
        date = self.now.date()
        record = self.write(4, 40, date=date, history={self.today.isoformat(): 12})
        state, crossed = watch.advance(state, record, self.now.timestamp())
        self.assertEqual(Decimal('11'), Decimal(state['spent']))
        self.assertTrue(crossed)

    def test_bad_data_never_allows(self):
        self.assertFalse(watch.gate(self.state, self.now.timestamp())[0])
        state = watch.begin(self.write(3), self.now.timestamp())
        watch.atomic_json(self.state, state)
        self.assertFalse(watch.gate(self.state, self.now.timestamp()+46)[0])
        with self.assertRaises(watch.BudgetUnavailable):
            watch.advance(state, self.write(4, 52), self.now.timestamp())
        with self.assertRaises(watch.BudgetUnavailable):
            watch.advance(state, self.write(2, 49), self.now.timestamp())
        # 显式短窗口与默认窗口分别核验，不能将 91 秒误当成超过默认的 600 秒。
        for limit, options in ((90, {"max_age": 90}), (600, {})):
            with self.subTest(limit=limit):
                stamp = self.now.timestamp() - limit
                os.utime(self.ledger, (stamp, stamp))
                watch.read_ledger(self.ledger, self.now.timestamp(), **options)
                os.utime(self.ledger, (stamp - 1, stamp - 1))
                with self.assertRaises(watch.BudgetUnavailable):
                    watch.read_ledger(self.ledger, self.now.timestamp(), **options)

    def test_missing_history_fails(self):
        state = watch.begin(self.write(5), self.now.timestamp())
        self.now += timedelta(days=1)
        with self.assertRaises(watch.BudgetUnavailable):
            watch.advance(state, self.write(1, 49, date=self.now.date()), self.now.timestamp())

    def test_forged_state_cannot_enable(self):
        for data in ({}, {'version': 1, 'paused': False, 'heartbeat': 'bad'},
                     {'version': 1, 'paused': 0, 'heartbeat': self.now.timestamp()}):
            self.state.write_text(json.dumps(data), encoding='utf8')
            self.assertFalse(watch.gate(self.state, self.now.timestamp())[0])

    def test_watch_pauses_before_popup_and_resumes_only_after_yes(self):
        # 无真实 UI：弹窗回调运行时检查磁盘状态，模拟用户点击“是”。
        self.now = datetime.now()
        self.write(1, 50)
        prompts = []
        sleeps = []
        def popup(text, *, confirm):
            prompts.append(text)
            self.assertTrue(confirm)
            state = json.loads(self.state.read_text('utf8'))
            self.assertTrue(state['paused'])
            self.assertFalse(watch.gate(self.state, datetime.now().timestamp())[0])
            return True
        def sleep(_):
            sleeps.append(1)
            if len(sleeps) == 1:
                self.write(11, 40)
            else:
                raise StopIteration
        with self.assertRaises(StopIteration):
            watch.watch(self.ledger, self.state, sleep=sleep, popup=popup)
        state = json.loads(self.state.read_text('utf8'))
        self.assertFalse(state['paused'])
        self.assertEqual('20', state['next_threshold'])
        self.assertEqual(1, len(prompts))

    def test_abnormal_spend_pauses_before_notification_and_preserves_ten_yuan_threshold(self):
        history, _ = anomaly.observe(None, now=0, total='0')
        for i in range(1, 13):
            history, _ = anomaly.observe(history, now=i*300, total=str(Decimal(i)/100))
        state = dict(version=1, spent='0.22', next_threshold='10', paused=False,
                     reason='', anomaly=history)
        state, event = watch.apply_anomaly(state, 3900)
        self.assertIsNotNone(event)
        self.assertTrue(state['paused'])
        self.assertEqual('abnormal_spend', state['reason'])
        state = watch.acknowledge(state, approved=True)
        self.assertEqual('10', state['next_threshold'])
        self.assertIsNone(state['anomaly_event'])

    def test_ten_yuan_and_anomaly_use_one_paused_event(self):
        history, _ = anomaly.observe(None, now=0, total='9.88')
        for i in range(1, 13):
            history, _ = anomaly.observe(history, now=i*300, total=str(Decimal('9.88')+Decimal(i)/100))
        state = dict(version=1, spent='10.10', next_threshold='10', paused=True,
                     reason='estimated_threshold', anomaly=history)
        state, event = watch.apply_anomaly(state, 3900)
        self.assertIsNotNone(event)
        self.assertEqual('estimated_threshold', state['reason'])
        self.assertTrue(state['paused'])

    def test_watch_persists_anomaly_pause_before_dialog(self):
        self.now = datetime.now()
        self.write(1, 50)
        alerts, sleeps = [], []
        sample = {'version': 1, 'start': 1, 'last': 1, 'start_total': '0',
                  'last_total': '0', 'baseline': [], 'status': 'observing'}
        event = {'estimatedWindow': '1', 'baselineMedian': '0.01', 'windowSeconds': 300}
        def popup(text, *, confirm):
            alerts.append(text)
            self.assertTrue(confirm)
            state = json.loads(self.state.read_text('utf8'))
            self.assertEqual('abnormal_spend', state['reason'])
            self.assertFalse(watch.gate(self.state, datetime.now().timestamp())[0])
            return True
        def sleep(_):
            sleeps.append(1)
            if len(sleeps) == 1:
                self.write(2, 49)
            else:
                raise StopIteration
        with patch('studio.dsh_anomaly.observe', side_effect=[(sample, None), (sample, event)]):
            with self.assertRaises(StopIteration):
                watch.watch(self.ledger, self.state, sleep=sleep, popup=popup)
        self.assertEqual(1, len(alerts))
        self.assertIn('明显高于近期历史', alerts[0])
        state = json.loads(self.state.read_text('utf8'))
        self.assertFalse(state['paused'])
        self.assertEqual('10', state['next_threshold'])


if __name__ == '__main__':
    unittest.main()
