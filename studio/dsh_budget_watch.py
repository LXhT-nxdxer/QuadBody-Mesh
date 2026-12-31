"""用户启用的 DSH 小鲸鱼估算用量守护；不修改账本或启动客户端。

本模块仅处理同一小鲸鱼账本的余额差额估算。上游进程必须读取 gate 状态并
在新派单前阻止执行；无法中断已启动或其他入口直接启动的客户端。
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import secrets
import time

from . import dsh_anomaly


class BudgetUnavailable(ValueError):
    pass


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise BudgetUnavailable('金额格式不正确')
    try:
        n = Decimal(str(value))
    except InvalidOperation as exc:
        raise BudgetUnavailable('金额格式不正确') from exc
    if not n.is_finite() or n < 0 or n > 1_000_000_000:
        raise BudgetUnavailable('金额不可用')
    return n


def read_ledger(path: Path, now: float, *, max_age: float = 600):
    path = Path(path)
    try:
        stat = path.stat()
        if not path.is_file() or path.is_symlink() or path.is_junction() or stat.st_size > 131072:
            raise BudgetUnavailable('账本不可用')
        age = now - stat.st_mtime
        if age < -30 or age > max_age:
            raise BudgetUnavailable('账本未及时更新')
        with path.open('r', encoding='utf8') as f:
            record = json.load(f, parse_float=Decimal)
        if not isinstance(record, dict) or record.get('lastCurrency') != 'CNY':
            raise BudgetUnavailable('账本币种或格式不可用')
        date = dt.date.fromisoformat(record['date'])
        if date != dt.datetime.fromtimestamp(now).date():
            raise BudgetUnavailable('账本日期未更新')
        today = number(record['todayUsage'])
        balance = number(record['lastBalance'])
        history = record.get('history')
        if not isinstance(history, dict):
            raise BudgetUnavailable('缺少历史账本')
        return dict(date=date, today=today, balance=balance, history=history)
    except (OSError, UnicodeError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        if isinstance(exc, BudgetUnavailable):
            raise
        raise BudgetUnavailable('账本读取失败') from exc


def begin(record, now: float):
    return dict(version=1, start_date=record['date'].isoformat(), start_today=str(record['today']),
                last_date=record['date'].isoformat(), last_today=str(record['today']),
                last_balance=str(record['balance']), next_threshold='10', spent='0', paused=False,
                reason='', heartbeat=now, source='小鲸鱼余额差额估算')


def advance(state, record, now: float):
    """跨天时只接受连续、存在的历史数据；异常保持暂停。"""
    if not isinstance(state, dict) or state.get('version') != 1:
        raise BudgetUnavailable('守护状态不可用')
    start = dt.date.fromisoformat(state['start_date'])
    last = dt.date.fromisoformat(state['last_date'])
    date = record['date']
    if date < last or (date - start).days > 29:
        raise BudgetUnavailable('账本日期回退或缺少历史数据')
    if record['balance'] > number(state['last_balance']) + Decimal('0.0001'):
        raise BudgetUnavailable('余额增加，可能充值或赠金变化，请核对估算')
    if date == last and record['today'] < number(state['last_today']):
        raise BudgetUnavailable('当日累计消费倒退，请核对')
    elapsed = record['today'] - number(state['start_today']) if date == start else -number(state['start_today'])
    day = start
    while day < date:
        raw = record['history'].get(day.isoformat())
        if raw is None:
            raise BudgetUnavailable('跨日账本不完整，请核对')
        elapsed += number(raw)
        day += dt.timedelta(days=1)
    if date != start:
        elapsed += record['today']
    if elapsed < number(state['spent']):
        raise BudgetUnavailable('累计估算倒退，请核对')
    new = dict(state, last_date=date.isoformat(), last_today=str(record['today']),
               last_balance=str(record['balance']), spent=str(elapsed), heartbeat=now)
    crossed = not state['paused'] and elapsed >= number(state['next_threshold'])
    if crossed:
        new.update(paused=True, reason='estimated_threshold')
    return new, crossed


def acknowledge(state, *, approved: bool):
    if not state.get('paused') or approved is not True:
        raise BudgetUnavailable('需要用户确认')
    value = number(state['spent'])
    return dict(state, paused=False, reason='', anomaly_event=None,
                next_threshold=str((value // 10 + 1) * 10))


def apply_anomaly(state, now: float):
    """记录速率观察；异常时先置暂停，弹窗由 watch 在状态落盘后处理。"""
    observations, event = dsh_anomaly.observe(state.get('anomaly'), now=now, total=state['spent'])
    result = dict(state, anomaly=observations)
    if event is not None:
        result['anomaly_event'] = event
        if not state['paused']:
            result.update(paused=True, reason='abnormal_spend')
    return result, event


def atomic_json(path: Path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name('.' + path.name + '.' + secrets.token_hex(8) + '.tmp')
    try:
        with tmp.open('x', encoding='utf8') as f:
            json.dump(value, f, ensure_ascii=False, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def gate(path: Path, now: float, *, max_age: float = 45):
    """每次派 DSH 前调用；无状态、过期、异常、达到阈值均不允许。"""
    try:
        data = json.loads(Path(path).read_text('utf8'))
        if data.get('version') != 1 or type(data.get('paused')) is not bool:
            raise ValueError
        stamp = data.get('heartbeat')
        if type(stamp) not in (int, float) or not -30 <= now - stamp <= max_age:
            raise ValueError
        if data['paused'] or data.get('reason'):
            return False, 'DSH 估算额度已暂停或需核查，请先回应提醒。'
        return True, ''
    except (OSError, ValueError, TypeError, AttributeError):
        return False, 'DSH 用量监测未运行或数据过期，暂不派发。'


def _popup(message: str, *, confirm: bool):
    import ctypes
    # 是/否对话框：只有用户亲自选择“是”才能继续，不自动确认。
    flags = 0x00000004 | 0x00000030 | 0x00010000 if confirm else 0x00000000 | 0x00000030 | 0x00010000
    return ctypes.windll.user32.MessageBoxW(None, message, 'DSH 用量守护（估算）', flags) == 6


def watch(ledger: Path, state_file: Path, *, sleep=time.sleep, popup=_popup):
    """进程持续运行期间检测；绝不把弹窗失败当作用户确认。"""
    if os.name != 'nt':
        raise BudgetUnavailable('桌面弹窗目前只支持 Windows')
    # msvcrt 文件锁由操作系统在进程退出时释放，禁止多个监视器同时修改基线。
    import msvcrt
    state_file.parent.mkdir(parents=True, exist_ok=True)
    lock_file = state_file.with_name('dsh-budget.lock')
    with lock_file.open('a+b') as lock:
        lock.seek(0, 2)
        if not lock.tell():
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise BudgetUnavailable('用量守护已经在运行') from exc
        try:
            now = time.time()
            if state_file.exists():
                state = json.loads(state_file.read_text('utf8'))
                if state.get('version') != 1:
                    raise BudgetUnavailable('无法恢复已有守护状态')
            else:
                state = begin(read_ledger(ledger, now), now)
                atomic_json(state_file, state)
            alerted = False
            source_down = False
            while True:
                now = time.time()
                try:
                    record = read_ledger(ledger, now)
                    state, crossed = advance(state, record, now)
                    state, anomaly = apply_anomaly(state, now)
                    atomic_json(state_file, state)
                    if source_down and state['reason'] == 'source_unavailable':
                        # 数据恢复也必须由人确认，绝不自动解除异常暂停。
                        alerted = False
                        source_down = False
                    if state['paused'] and (crossed or not alerted):
                        alerted = True
                        if state['reason'] in ('estimated_threshold', 'source_unavailable', 'abnormal_spend'):
                            cause = {'estimated_threshold': '已达到提醒阈值', 'source_unavailable': '账本已恢复，但请先核对金额',
                                     'abnormal_spend': '最近的估算消费明显高于近期历史'}[state['reason']]
                            if anomaly and state['reason'] == 'estimated_threshold':
                                cause += '，且消费速率明显高于近期历史'
                            prompt = ('自启用以来 DSH 小鲸鱼估算消费约 ¥' + f"{number(state['spent']):.2f}" +
                                      '，' + cause + '。后续受控派单已暂停；在途调用可能继续消费。\n\n'
                                      '这不是官方账单。选择“是”确认继续，选择“否”保持暂停。')
                            if popup(prompt, confirm=True):
                                # 用户回应前重新确认账本，以免 stale 时误放行。
                                record = read_ledger(ledger, time.time())
                                state, _ = advance(state, record, time.time())
                                state = acknowledge(state, approved=True)
                                state['heartbeat'] = time.time()
                                atomic_json(state_file, state)
                                alerted = False
                        else:
                            popup('用量来源异常，后续受控派单已暂停。请检查小鲸鱼账本后再处理。', confirm=False)
                    elif not state['paused']:
                        alerted = False
                except (BudgetUnavailable, OSError, ValueError, KeyError, TypeError):
                    # 先持久化暂停再提示，保证弹窗期间不能派新单。
                    state = dict(state, paused=True, reason='source_unavailable', heartbeat=time.time())
                    atomic_json(state_file, state)
                    source_down = True
                    if not alerted:
                        alerted = True
                        popup('小鲸鱼账本过期、重置或不可用，后续受控派单已暂停。请先核对用量来源。', confirm=False)
                sleep(10)
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def main():
    import argparse
    parser = argparse.ArgumentParser(description='DSH 小鲸鱼估算用量守护，不设置开机自启')
    parser.add_argument('--ledger', type=Path, required=True)
    parser.add_argument('--state', type=Path, required=True)
    args = parser.parse_args()
    watch(args.ledger, args.state)


if __name__ == '__main__':
    main()
