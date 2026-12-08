"""字段字典的通用数据模型（标准库实现，无第三方依赖）。

约定：
- 所有业务表统一含 id / org_id / site_id / created_at / created_by / updated_at / deleted_at。
- 金额一律以「分」存整数。
- 写策略（write_policy）决定字段能否被人工填写，是验收标准 2 的落点。
"""

from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from typing import Dict, List, Tuple

# ── 写策略取值 ────────────────────────────────────────────────────────────
MANUAL = "manual"                 # 人工可填写（可编辑）
SYSTEM_DEFAULT = "system_default"  # 系统生成默认值，之后人工不可改
SYSTEM_COMPUTED = "system_computed"  # 系统计算，**不可手填**（验收标准 2）
IMMUTABLE = "immutable"           # 一次性写入，之后任何角色都不可改

WRITE_POLICIES: Tuple[str, ...] = (MANUAL, SYSTEM_DEFAULT, SYSTEM_COMPUTED, IMMUTABLE)

# ── 字段属性集合（验收标准 3：字段属性完整）────────────────────────────────
# 每个字段必须同时具备下面全部属性，缺一即视为属性不完整。
REQUIRED_FIELD_ATTRIBUTES: Tuple[str, ...] = (
    "name",             # 英文标识（snake_case，接口与数据库列名一致）
    "label",            # 中文名称
    "type",             # 逻辑类型
    "sql_type",         # 物理类型（PostgreSQL）
    "nullable",         # 是否允许为空
    "required",         # 是否必填
    "default",          # 默认值（显式登记，无默认值写「无」）
    "write_policy",     # 写策略
    "source",           # 来源（录入方 / 写入方）
    "computation",      # 计算口径（非计算字段写「不适用」）
    "validation",       # 校验规则
    "refs",             # 枚举 / 外键 / 接口引用
    "index",            # 索引与唯一约束
    "example",          # 虚构示例值
    "sensitivity",      # 敏感级别
    "owner_module",     # 责任模块（哪个工单实现）
    "notes",            # 备注
)

# ── 逻辑类型白名单 ────────────────────────────────────────────────────────
ALLOWED_TYPES: Tuple[str, ...] = (
    "uuid",
    "string",
    "text",
    "integer",
    "boolean",
    "timestamptz",
    "enum",
    "string[]",
    "jsonb",
)


@dataclass(frozen=True)
class EnumMember:
    """一个枚举取值的完整定义。"""

    code: str
    label: str
    description: str
    terminal: bool = False           # 是否终态（不可再流转）
    auto_transition: str = "不适用"  # 系统自动流转触发条件
    writable: bool = True            # 是否允许人工选定该取值


@dataclass(frozen=True)
class EnumDefinition:
    """一个枚举的完整定义（含取值集合、默认值、写权限）。"""

    code: str
    label: str
    description: str
    members: Tuple[EnumMember, ...]
    default: str
    writable_scope: str
    storage: str = "text"
    notes: str = ""


@dataclass(frozen=True)
class Field:
    """一个字段的完整属性集合。"""

    name: str
    label: str
    type: str
    sql_type: str
    nullable: bool
    required: bool
    default: str
    write_policy: str
    source: str
    computation: str
    validation: str
    refs: str
    index: str
    example: str
    sensitivity: str
    owner_module: str
    notes: str = ""

    def as_dict(self) -> Dict[str, object]:
        return {name: getattr(self, name) for name in REQUIRED_FIELD_ATTRIBUTES}

    @property
    def is_system_computed(self) -> bool:
        return self.write_policy == SYSTEM_COMPUTED


@dataclass(frozen=True)
class MetricRule:
    """一个系统计算指标的口径定义（交付物：系统计算字段清单）。"""

    field: str
    label: str
    source_object: str        # 数据来源对象
    metric_expr: str          # 计算口径
    trigger: str              # 重算触发时机
    reconcile: str            # 对账/兜底重算方式
    manual_write: str         # 是否允许人工填写（恒为「不允许」）
    enforce_point: str        # 强制点（API 层 + 数据库层）
    notes: str = ""


@dataclass(frozen=True)
class IntegrationPoint:
    """依赖的其它工单接口 / 关联对象（对接点）。"""

    key: str
    label: str
    kind: str           # 外键关联 / HTTP 接口 / 内部事件
    contract: str
    owner_module: str
    stub: str           # 本单提供的桩实现位置
    notes: str = ""


@dataclass
class Dictionary:
    """活动对象字段字典的顶层容器。"""

    object_code: str
    object_label: str
    stage: str
    module: str
    common_columns: List[Field] = dc_field(default_factory=list)
    business_fields: List[Field] = dc_field(default_factory=list)
    enums: Dict[str, EnumDefinition] = dc_field(default_factory=dict)
    metrics: List[MetricRule] = dc_field(default_factory=list)
    integration_points: List[IntegrationPoint] = dc_field(default_factory=list)
    cross_field_rules: List[Tuple[str, str]] = dc_field(default_factory=list)
    db_constraints: List[Tuple[str, str]] = dc_field(default_factory=list)

    def all_fields(self) -> List[Field]:
        return list(self.common_columns) + list(self.business_fields)

    def field(self, name: str) -> Field:
        for f in self.all_fields():
            if f.name == name:
                return f
        raise KeyError(name)

    def computed_fields(self) -> List[Field]:
        return [f for f in self.all_fields() if f.is_system_computed]

    def metric(self, field: str) -> MetricRule:
        for m in self.metrics:
            if m.field == field:
                return m
        raise KeyError(field)
