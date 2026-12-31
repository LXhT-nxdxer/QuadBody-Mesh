"""DSH 支出阈值判定；只计算，不获取账单、不弹窗、不启动或暂停任务。

累计消费必须来自同一账户与同一计费口径，且由调用方验证数据来源和时间。
数据不可信、过期或累计值倒退时阻止进一步派单，而不是当作零元。
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal


class SpendGuardError(ValueError):
    pass


def _amount(value: str) -> Decimal:
    if not isinstance(value, str) or len(value) > 40:
        raise SpendGuardError('消费金额无效')
    try:
        number = Decimal(value)
    except InvalidOperation as exc:
        raise SpendGuardError('消费金额无效') from exc
    if not number.is_finite() or number < 0 or number > Decimal('1000000000'):
        raise SpendGuardError('消费金额无效')
    return number


@dataclass(frozen=True, slots=True)
class SpendState:
    source_id: str
    baseline: Decimal
    last_total: Decimal
    next_threshold: Decimal
    paused: bool = False


def begin(source_id: str, total: str, *, fresh: bool) -> SpendState:
    """用户选择启用时建立基线；首次调用只接受已确认新鲜的读数。"""
    if not isinstance(source_id, str) or not source_id or len(source_id) > 128 or fresh is not True:
        raise SpendGuardError('无法确认实时计费来源，未建立基线')
    value = _amount(total)
    return SpendState(source_id, value, value, Decimal('10'))


def observe(state: SpendState, *, source_id: str, total: str, fresh: bool) -> tuple[SpendState, Literal['continue', 'alert', 'paused']]:
    """阈值越过时仅返回待处理事件；调用方必须先阻止后续派单。"""
    if not isinstance(state, SpendState) or fresh is not True or source_id != state.source_id:
        raise SpendGuardError('账本过期或计费来源改变，请暂停并核查')
    current = _amount(total)
    if current < state.last_total:
        raise SpendGuardError('累计消费倒退，可能发生重置或切换账户，请暂停并核查')
    spent = current - state.baseline
    if state.paused:
        return SpendState(source_id, state.baseline, current, state.next_threshold, True), 'paused'
    if spent >= state.next_threshold:
        return SpendState(source_id, state.baseline, current, state.next_threshold, True), 'alert'
    return SpendState(source_id, state.baseline, current, state.next_threshold), 'continue'


def acknowledge(state: SpendState, *, user_confirmed: bool) -> SpendState:
    """仅由明确的用户确认调用，跳过已经跨过的档位，不重复弹窗。"""
    if not isinstance(state, SpendState) or not state.paused or user_confirmed is not True:
        raise SpendGuardError('需要用户明确确认后才能继续')
    spent = state.last_total - state.baseline
    threshold = (spent // Decimal('10') + 1) * Decimal('10')
    return SpendState(state.source_id, state.baseline, state.last_total, threshold)
