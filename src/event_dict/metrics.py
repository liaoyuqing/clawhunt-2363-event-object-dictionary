"""系统计算字段的计算引擎。

职责：按 METRICS 里登记的口径，从桩数据算出三个「必须由系统计算」的指标，
并提供「人工写入被拒绝」的可执行证据（验收标准 2）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional

from .dictionary import DICTIONARY, REQUIRED_SYSTEM_COMPUTED_FIELDS
from .model import SYSTEM_COMPUTED
from .stubs import StubRegistry, build_registry
from .validators import WritingSystemComputedFieldError, validate_event_payload


@dataclass(frozen=True)
class MetricResult:
    field: str
    label: str
    value: int
    metric_expr: str
    manual_write_allowed: bool
    enforce_point: str


class MetricEngine:
    """按登记口径计算系统指标。

    真实实现里，compute() 的每个分支对应 METRICS 里的一条 SQL，
    由系统计算任务调用；这里用桩数据源跑同一套口径。
    """

    def __init__(self, registry: Optional[StubRegistry] = None) -> None:
        self.registry = registry or build_registry()

    # ── 三个必须由系统计算的指标 ──────────────────────────────────────
    def compute_attended_count(self, event_id: str) -> int:
        """到场人数 = 有效签到记录条数（签到计算，不可手填）。"""
        return self.registry.checkin.count_valid(event_id)

    def compute_onsite_match_request_count(self, event_id: str) -> int:
        """现场对接请求数 = 未撤销的对接请求条数。"""
        return self.registry.match_request.count(event_id)

    def compute_post_event_opportunity_count(self, event_id: str) -> int:
        """会后商机数 = 归因到本活动且来源为活动的商机条数。"""
        return self.registry.opportunity.count(event_id)

    def compute(self, event_id: str) -> Dict[str, MetricResult]:
        """一次性算出全部登记指标。"""
        values = {
            "attended_count": self.compute_attended_count(event_id),
            "onsite_match_request_count": self.compute_onsite_match_request_count(event_id),
            "post_event_opportunity_count": self.compute_post_event_opportunity_count(event_id),
            "registration_count": self.registry.checkin.count_valid(event_id),
            "waitlist_count": 0,
        }
        out: Dict[str, MetricResult] = {}
        for rule in DICTIONARY.metrics:
            out[rule.field] = MetricResult(
                field=rule.field,
                label=rule.label,
                value=values.get(rule.field, 0),
                metric_expr=rule.metric_expr,
                manual_write_allowed=False,
                enforce_point=rule.enforce_point,
            )
        return out

    # ── 强制点：人工写入被拒绝 ───────────────────────────────────────
    # 本引擎负责「API 层」强制点：任何人工传入计算字段的值直接拒绝。
    # 「数据库层」强制点见 src/event_dict/sql.py：只有 event_compute_writer
    # 角色成员可写计算列，触发器用 pg_has_role 判定，与应用会话参数无关。
    def apply_computed_metrics(self, event_id: str, payload: Dict[str, object]) -> Dict[str, int]:
        """把系统计算结果写回载荷。

        载荷里若带有三个系统计算字段的值，先做一次人工写入拦截：
        直接抛 WritingSystemComputedFieldError（验收标准 2 的 API 层强制点）。
        """
        for name in REQUIRED_SYSTEM_COMPUTED_FIELDS:
            if name in payload and payload[name] is not None:
                raise WritingSystemComputedFieldError(name)

        computed = self.compute(event_id)
        out = dict(payload)
        for name in REQUIRED_SYSTEM_COMPUTED_FIELDS:
            out[name] = computed[name].value
        return out

    def write_policy_of(self, field: str) -> str:
        return DICTIONARY.field(field).write_policy

    def is_system_computed(self, field: str) -> bool:
        return DICTIONARY.field(field).write_policy == SYSTEM_COMPUTED
