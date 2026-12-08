"""字段字典的校验器：把字典里的约束变成可执行的校验函数。

本模块是「字典不只是文档」的落地：验收标准 2 的「不可手填」在这里真正被执行
（WritingSystemComputedFieldError），验收标准 1 的枚举与状态机在这里真正被检验。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from .dictionary import (
    DICTIONARY,
    ENROLLMENT_STATUS,
    EVENT_STATUS,
    EVENT_TYPE,
    REQUIRED_SYSTEM_COMPUTED_FIELDS,
)
from .model import MANUAL, SYSTEM_COMPUTED, Field


class ValidationError(Exception):
    """字段字典校验失败。"""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(f"{field}: {message}")
        self.field = field
        self.message = message


class WritingSystemComputedFieldError(ValidationError):
    """试图人工填写系统计算字段（验收标准 2 的强制点）。"""

    def __init__(self, field: str) -> None:
        super().__init__(field, "该字段由系统计算，不接受人工填写")


def _enum_codes(enum_def) -> Tuple[str, ...]:
    return tuple(m.code for m in enum_def.members)


def validate_event_payload(
    payload: Mapping[str, Any],
    *,
    now: Optional[datetime] = None,
    existing_registration_count: int = 0,
) -> None:
    """校验一份活动写入载荷；不合法直接抛 ValidationError。

    校验顺序：系统计算字段禁写 -> 枚举合法 -> 必填/可空 -> 取值范围 -> 跨字段规则。
    """
    if now is None:
        now = datetime.now(timezone.utc)

    # ① 系统计算字段不可手填（验收标准 2）
    for name in REQUIRED_SYSTEM_COMPUTED_FIELDS:
        if name in payload and payload[name] is not None:
            raise WritingSystemComputedFieldError(name)

    # ② 枚举合法性（验收标准 1）
    if "event_type" in payload:
        if payload["event_type"] not in _enum_codes(EVENT_TYPE):
            raise ValidationError("event_type", f"非法取值 {payload['event_type']!r}，"
                                              f"合法取值：{', '.join(_enum_codes(EVENT_TYPE))}")
    if "status" in payload:
        if payload["status"] not in _enum_codes(EVENT_STATUS):
            raise ValidationError("status", f"非法取值 {payload['status']!r}，"
                                             f"合法取值：{', '.join(_enum_codes(EVENT_STATUS))}")

    # ③ 必填与可空
    for f in DICTIONARY.all_fields():
        if f.name not in payload:
            continue
        value = payload[f.name]
        if value is None:
            if not f.nullable:
                raise ValidationError(f.name, "不可为空")
            continue
        if f.required and value is None:
            raise ValidationError(f.name, "必填")
        if value == "" and f.nullable is False and f.type == "string":
            raise ValidationError(f.name, "不可为空字符串")

    # ④ 取值范围
    if "title" in payload and payload["title"] is not None:
        title = str(payload["title"]).strip()
        if not (2 <= len(title) <= 120):
            raise ValidationError("title", f"长度须在 2–120 之间，当前 {len(title)}")

    if "capacity" in payload and payload["capacity"] is not None:
        cap = payload["capacity"]
        if not isinstance(cap, int) or isinstance(cap, bool):
            raise ValidationError("capacity", "必须是整数")
        if not (1 <= cap <= 10000):
            raise ValidationError("capacity", f"取值须在 1–10000 之间，当前 {cap}")
        if existing_registration_count > cap:
            raise ValidationError("capacity",
                                  f"不得小于已通过的报名人数 {existing_registration_count}")

    if "topic_tags" in payload and payload["topic_tags"] is not None:
        tags = payload["topic_tags"]
        if not isinstance(tags, list):
            raise ValidationError("topic_tags", "必须是数组")
        uniq = list(dict.fromkeys(tags))
        if not (1 <= len(uniq) <= 10):
            raise ValidationError("topic_tags", f"去重后须有 1–10 个标签，当前 {len(uniq)}")
        for t in uniq:
            if not isinstance(t, str) or not (1 <= len(t) <= 24):
                raise ValidationError("topic_tags", f"标签长度须在 1–24 之间：{t!r}")

    if "speakers" in payload and payload["speakers"] is not None:
        speakers = payload["speakers"]
        if not isinstance(speakers, list):
            raise ValidationError("speakers", "必须是数组")
        if len(speakers) > 20:
            raise ValidationError("speakers", f"最多 20 位嘉宾，当前 {len(speakers)}")
        for sp in speakers:
            if not isinstance(sp, dict):
                raise ValidationError("speakers", "每个嘉宾必须是对象")
            for key in ("name", "role", "org_name"):
                if key not in sp or not sp[key]:
                    raise ValidationError("speakers", f"嘉宾缺少必填项 {key}")
            if sp["role"] not in _enum_codes(ENROLLMENT_STATUS) and sp["role"] not in (
                "speaker", "guest", "host", "mentor"
            ):
                raise ValidationError("speakers", f"非法嘉宾角色 {sp['role']!r}")

    if "timezone" in payload and payload["timezone"] is not None:
        if not re.fullmatch(r"[A-Za-z_]+(?:/[A-Za-z_+\-0-9]+)+", str(payload["timezone"])):
            raise ValidationError("timezone", "必须是合法 IANA 时区名，例如 Asia/Shanghai")

    # ⑤ 时间与跨字段规则
    starts_at = payload.get("starts_at")
    ends_at = payload.get("ends_at")
    deadline = payload.get("registration_deadline")
    opened_at = payload.get("registration_opened_at")

    def _as_dt(v: Any) -> Optional[datetime]:
        if v is None:
            return None
        if isinstance(v, datetime):
            return v
        return datetime.fromisoformat(str(v))

    s = _as_dt(starts_at)
    e = _as_dt(ends_at)
    d = _as_dt(deadline)
    o = _as_dt(opened_at)

    if s and e:
        if e <= s:
            raise ValidationError("ends_at", "必须晚于 starts_at")
        if (e - s) > timedelta(hours=72):
            raise ValidationError("ends_at", "单场时长上限 72 小时")

    if d and s and d >= s:
        raise ValidationError("registration_deadline", "必须早于 starts_at")
    if o and d and o >= d:
        raise ValidationError("registration_opened_at", "必须早于 registration_deadline")
    if d and d < now:
        raise ValidationError("registration_deadline", "不得早于当前时间")
    if s and s < now and payload.get("status") == "draft":
        raise ValidationError("starts_at", "草稿态的开始时间不得早于当前时间")

    if payload.get("require_approval") is True and payload.get("allow_waitlist") is False:
        raise ValidationError("allow_waitlist", "需要审核时必须允许候补")
    if payload.get("event_type") == "closed_meeting" and payload.get("require_approval") is False:
        raise ValidationError("require_approval", "闭门会必须开启审核")

    if payload.get("status") in ("registration_open", "upcoming"):
        if payload.get("site_unit_id") in (None, "") and "site_unit_id" in payload:
            raise ValidationError("site_unit_id", "进入报名后必须确定场地")
        if payload.get("capacity") in (None, ""):
            raise ValidationError("capacity", "进入报名后必须确定容量")


# ══════════════════════════════════════════════════════════════════════════
# 状态机
# ══════════════════════════════════════════════════════════════════════════

# 允许的人工流转。系统按时间自动流转的边见 EVENT_STATUS.members[].auto_transition。
ALLOWED_MANUAL_TRANSITIONS: Dict[str, Tuple[str, ...]] = {
    "draft": ("registration_open", "cancelled"),
    "registration_open": ("upcoming", "cancelled"),
    "upcoming": ("ongoing", "cancelled"),
    "ongoing": ("finished", "cancelled"),
    "finished": (),
    "cancelled": (),
}


def assert_transition_allowed(current: str, target: str) -> None:
    """校验状态流转合法性；终态不可再流转。"""
    if current not in ALLOWED_MANUAL_TRANSITIONS:
        raise ValidationError("status", f"未知状态 {current!r}")
    if target not in _enum_codes(EVENT_STATUS):
        raise ValidationError("status", f"非法状态 {target!r}")
    if target not in ALLOWED_MANUAL_TRANSITIONS[current]:
        raise ValidationError("status", f"不允许从 {current} 流转到 {target}")


def next_status_by_clock(
    status: str,
    *,
    now: datetime,
    registration_deadline: Optional[datetime],
    starts_at: Optional[datetime],
    ends_at: Optional[datetime],
) -> str:
    """按时间推进状态（系统自动流转）。返回推进后的状态；不满足条件时返回原状态。"""
    if status in ("finished", "cancelled", "draft"):
        return status
    if status == "registration_open":
        reached = False
        if registration_deadline is not None and now >= registration_deadline:
            reached = True
        if starts_at is not None and now >= starts_at:
            reached = True
        if reached:
            return "upcoming"
        return status
    if status == "upcoming":
        if starts_at is not None and now >= starts_at:
            return "ongoing"
        return status
    if status == "ongoing":
        if ends_at is not None and now >= ends_at:
            return "finished"
        return status
    return status


# ══════════════════════════════════════════════════════════════════════════
# 完整性自检
# ══════════════════════════════════════════════════════════════════════════

def check_dictionary_integrity() -> List[str]:
    """检查字典自身的完整性，返回问题清单（空列表表示无问题）。"""
    problems: List[str] = []
    fields = DICTIONARY.all_fields()

    # 字段属性完整（验收标准 3）
    from .model import REQUIRED_FIELD_ATTRIBUTES
    for f in fields:
        for attr in REQUIRED_FIELD_ATTRIBUTES:
            value = getattr(f, attr, None)
            if value is None or (isinstance(value, str) and not value.strip()):
                problems.append(f"字段 {f.name} 缺少属性 {attr}")

    # 状态 6 个、类型 5 种（验收标准 1）
    if len(EVENT_STATUS.members) != 6:
        problems.append(f"状态枚举应有 6 个取值，实际 {len(EVENT_STATUS.members)}")
    if len(EVENT_TYPE.members) != 5:
        problems.append(f"类型枚举应有 5 种取值，实际 {len(EVENT_TYPE.members)}")

    # 三个系统计算字段必须存在且标记为 system_computed（验收标准 2）
    for name in REQUIRED_SYSTEM_COMPUTED_FIELDS:
        try:
            f = DICTIONARY.field(name)
        except KeyError:
            problems.append(f"缺少系统计算字段 {name}")
            continue
        if f.write_policy != SYSTEM_COMPUTED:
            problems.append(f"字段 {name} 的写策略应为 system_computed，实际 {f.write_policy}")
        if "不接受人工填写" not in f.validation and "拒绝" not in f.validation:
            problems.append(f"字段 {name} 的校验规则未声明拒绝人工写入")
        try:
            m = DICTIONARY.metric(name)
        except KeyError:
            problems.append(f"字段 {name} 缺少系统计算口径（MetricRule）")
            continue
        if "不允许" not in m.manual_write:
            problems.append(f"字段 {name} 的计算口径未声明不允许人工填写")

    # 每个计算字段都必须有 enforce_point
    for m in DICTIONARY.metrics:
        if not m.enforce_point.strip():
            problems.append(f"计算口径 {m.field} 缺少强制点描述")

    # 枚举 code 不得重复
    for enum_def in DICTIONARY.enums.values():
        codes = [m.code for m in enum_def.members]
        if len(codes) != len(set(codes)):
            problems.append(f"枚举 {enum_def.code} 存在重复 code")

    # 字段名不得重复
    names = [f.name for f in fields]
    if len(names) != len(set(names)):
        problems.append("存在重复字段名")

    # 跨字段规则引用的字段必须存在（枚举取值码与关键字不算字段引用）
    known = set(names)
    enum_codes = {m.code for e in DICTIONARY.enums.values() for m in e.members}
    sql_keywords = {
        "and", "or", "not", "in", "null", "true", "false", "is", "select",
        "from", "where", "count", "distinct",
    }
    for rule, _desc in DICTIONARY.cross_field_rules:
        for token in re.findall(r"[a-z_]{4,}", rule):
            if token in sql_keywords or token in enum_codes:
                continue
            if token not in known:
                problems.append(f"跨字段规则引用了不存在的字段：{token}")

    return problems


def field_summary_rows() -> List[Dict[str, str]]:
    """导出字段摘要表（供文档生成与 JSON 导出使用）。"""
    rows: List[Dict[str, str]] = []
    for f in DICTIONARY.all_fields():
        rows.append({
            "字段": f.name,
            "中文名": f.label,
            "类型": f.type,
            "物理类型": f.sql_type,
            "可空": "是" if f.nullable else "否",
            "必填": "是" if f.required else "否",
            "默认值": f.default,
            "写策略": f.write_policy,
            "来源": f.source,
            "计算口径": f.computation,
            "校验规则": f.validation,
            "引用": f.refs,
            "索引": f.index,
            "示例值": f.example,
            "敏感级别": f.sensitivity,
            "责任模块": f.owner_module,
            "备注": f.notes,
        })
    return rows
