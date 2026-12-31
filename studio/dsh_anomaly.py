"""基于历史消费速率的异常提示，不读取账本、不发送通知。

这是小鲸鱼余额差额估算的异常提示，不是账单核对或盗用检测。
基线不足时返回 observing，不能表示消费正常。
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import math
from statistics import median

WINDOW_SECONDS = 300
MIN_BASELINE_WINDOWS = 12
MAX_BASELINE_WINDOWS = 24


class AnomalyDataError(ValueError):
    pass


def _decimal(value):
    if not isinstance(value, str) or len(value) > 40:
        raise AnomalyDataError('金额格式不正确')
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise AnomalyDataError('金额格式不正确') from exc
    if not result.is_finite() or result < 0 or result > Decimal('1000000000'):
        raise AnomalyDataError('金额不合法')
    return result


def observe(state, *, now, total):
    """输入单调累计估算金额；返回新状态及异常事件（没有则 None）。

    每个完整约 5 分钟窗口计算一次。只使用此前非零窗口训练基线；至少
    12 个有效窗口后，超过历史中位数 6 倍且超出中位绝对偏差 8 倍才提醒。
    异常窗口不参与基线，断更超过两个窗口重置采样而非臆造中间值。
    """
    if type(now) not in (int, float) or not math.isfinite(now):
        raise AnomalyDataError('时间不合法')
    current = _decimal(total)
    if state is None:
        return dict(version=1, start=now, start_total=str(current), last=now,
                    last_total=str(current), baseline=[], status='observing'), None
    if not isinstance(state, dict) or state.get('version') != 1:
        raise AnomalyDataError('历史数据不合法')
    start, last = state.get('start'), state.get('last')
    baseline = state.get('baseline')
    if (type(start) not in (int, float) or type(last) not in (int, float)
            or not math.isfinite(start) or not math.isfinite(last)
            or not start <= last <= now or not isinstance(baseline, list)
            or len(baseline) > MAX_BASELINE_WINDOWS):
        raise AnomalyDataError('历史采样不合法')
    vals = [_decimal(value) for value in baseline]
    if any(value <= 0 for value in vals):
        raise AnomalyDataError('历史有效样本不合法')
    previous, first = _decimal(state.get('last_total')), _decimal(state.get('start_total'))
    if current < previous or previous < first:
        raise AnomalyDataError('累计消费倒退')
    if now - last > 2 * WINDOW_SECONDS:
        return dict(version=1, start=now, start_total=str(current), last=now,
                    last_total=str(current), baseline=[], status='observing'), None
    if now - start < WINDOW_SECONDS:
        return dict(state, last=now, last_total=str(current)), None
    # 窗口不整除时归一化为五分钟，以避免下一采样稍晚造成虚高。
    rate = (current - first) * Decimal(WINDOW_SECONDS) / Decimal(str(now - start))
    event = None
    if len(vals) >= MIN_BASELINE_WINDOWS:
        normal = median(vals)
        mad = median([abs(v - normal) for v in vals])
        limit = max(normal * 6, normal + mad * 8)
        if normal > 0 and rate > limit:
            event = {'estimatedWindow': str(rate), 'baselineMedian': str(normal),
                     'windowSeconds': WINDOW_SECONDS}
    if rate > 0 and event is None:
        vals = (vals + [rate])[-MAX_BASELINE_WINDOWS:]
    status = 'ready' if len(vals) >= MIN_BASELINE_WINDOWS else 'observing'
    return dict(version=1, start=now, start_total=str(current), last=now,
                last_total=str(current), baseline=[str(v) for v in vals], status=status), event
