"""Risk rules independent from persistence; provisional risk ranking is explicit."""
from datetime import datetime, timezone
from dataclasses import dataclass
from typing import Literal


def to_utc(value: datetime) -> datetime:
    """Reject ambiguous naive times at the boundary, normalize aware times."""
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("時間必須包含時區")
    return value.astimezone(timezone.utc)


def validate_inspection_values(damage_level: int, usage_days_since_service: int) -> None:
    """Validate the two specified integer fields; no foreign-key validation."""
    if type(damage_level) is not int or not 0 <= damage_level <= 3:
        raise ValueError("損耗等級必須為 0 至 3 的整數")
    if type(usage_days_since_service) is not int or usage_days_since_service < 0:
        raise ValueError("使用天數必須為非負整數")


def is_overdue(*, status: str, end_at: datetime, now: datetime) -> bool:
    """Only checked_out rentals with now strictly after end_at are overdue."""
    end_utc, now_utc = to_utc(end_at), to_utc(now)
    return status == "checked_out" and now_utc > end_utc


def requires_manual_inspection(damage_level: int) -> bool:
    """Return the >=2 manual-inspection trigger, not a severity/alert policy."""
    validate_inspection_values(damage_level, 0)
    return damage_level >= 2



@dataclass(frozen=True)
class MaintenanceThresholds:
    """No production defaults: supplied explicitly per equipment category."""
    calendar_days: int
    usage_days: int

    def __post_init__(self):
        for value in (self.calendar_days, self.usage_days):
            if type(value) is not int or value <= 0:
                raise ValueError('保養門檻必須為正整數')


@dataclass(frozen=True)
class RiskInput:
    category: str
    calendar_days_since_service: int | None
    usage_days_since_service: int | None
    recent_damage: int | None
    historical_max_damage: int | None  # within the period the caller considers relevant
    unit_status: str | None


@dataclass(frozen=True)
class RiskResult:
    level: Literal['low', 'medium', 'high'] | None
    reasons: tuple[str, ...]
    missing: tuple[str, ...]
    service_due: bool
    recommendation: str


def assess_risk(data: RiskInput, policies: dict[str, MaintenanceThresholds]) -> RiskResult:
    """Proposed rule ranking, not a validated failure probability or final policy."""
    threshold = policies.get(data.category)
    missing = [name for name in ('calendar_days_since_service', 'usage_days_since_service',
               'recent_damage', 'historical_max_damage', 'unit_status') if getattr(data, name) is None]
    if threshold is None:
        missing.append('category_thresholds')
    for v in (data.calendar_days_since_service, data.usage_days_since_service):
        if v is not None and (type(v) is not int or v < 0):
            raise ValueError('天數必須是非負整數')
    for v in (data.recent_damage, data.historical_max_damage):
        if v is not None:
            validate_inspection_values(v, 0)
    if data.unit_status not in (None, 'available', 'maintenance', 'retired'):
        raise ValueError('未知器材狀態')
    reasons = []
    due = False
    if threshold:
        for val, limit, reason in (
            (data.calendar_days_since_service, threshold.calendar_days, 'calendar_threshold_exceeded'),
            (data.usage_days_since_service, threshold.usage_days, 'usage_threshold_exceeded'),
        ):
            if val is not None and val > limit:
                due = True
                reasons.append(reason)
    high = data.unit_status in ('maintenance', 'retired') or any(
        v is not None and v >= 2 for v in (data.recent_damage, data.historical_max_damage))
    if high:
        reasons.append('manual_review_required')
    mild = 1 in (data.recent_damage, data.historical_max_damage)
    if mild:
        reasons.append('mild_damage')
    level = None if missing else ('high' if high else 'medium' if due or mild else 'low')
    recommendation = '安排人工檢查' if high else '安排保養' if due else '補齊資料' if missing else '持續觀察'
    return RiskResult(level, tuple(reasons), tuple(missing), due, recommendation)
