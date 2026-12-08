"""活动对象字段字典（工单 2363 / S1-DD-012）。"""

from .dictionary import DICTIONARY, ENUM_DEFINITIONS, REQUIRED_SYSTEM_COMPUTED_FIELDS
from .model import (
    IMMUTABLE,
    MANUAL,
    SYSTEM_COMPUTED,
    SYSTEM_DEFAULT,
    Dictionary,
    EnumDefinition,
    EnumMember,
    Field,
    IntegrationPoint,
    MetricRule,
)

__all__ = [
    "DICTIONARY",
    "ENUM_DEFINITIONS",
    "REQUIRED_SYSTEM_COMPUTED_FIELDS",
    "Dictionary",
    "EnumDefinition",
    "EnumMember",
    "Field",
    "IntegrationPoint",
    "MetricRule",
    "MANUAL",
    "SYSTEM_DEFAULT",
    "SYSTEM_COMPUTED",
    "IMMUTABLE",
]

__version__ = "1.0.0"
