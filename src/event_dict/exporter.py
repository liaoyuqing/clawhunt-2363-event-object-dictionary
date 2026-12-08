"""把字段字典导出成 JSON / Markdown / CSV。

导出物是交付物的一部分，平台只读文本，所以导出的内容必须与字典同源、可复跑。
"""

from __future__ import annotations

import csv
import io
import json
from typing import Dict, List

from .dictionary import DICTIONARY
from .model import REQUIRED_FIELD_ATTRIBUTES, SYSTEM_COMPUTED


def export_json() -> str:
    """导出完整字典为 JSON 字符串。"""
    data: Dict[str, object] = {
        "object": {
            "code": DICTIONARY.object_code,
            "label": DICTIONARY.object_label,
            "stage": DICTIONARY.stage,
            "module": DICTIONARY.module,
        },
        "common_columns": [f.as_dict() for f in DICTIONARY.common_columns],
        "business_fields": [f.as_dict() for f in DICTIONARY.business_fields],
        "enums": {
            code: {
                "code": e.code,
                "label": e.label,
                "description": e.description,
                "default": e.default,
                "writable_scope": e.writable_scope,
                "storage": e.storage,
                "notes": e.notes,
                "members": [
                    {
                        "code": m.code,
                        "label": m.label,
                        "description": m.description,
                        "terminal": m.terminal,
                        "auto_transition": m.auto_transition,
                        "writable": m.writable,
                    }
                    for m in e.members
                ],
            }
            for code, e in DICTIONARY.enums.items()
        },
        "system_computed_fields": [
            {
                "field": m.field,
                "label": m.label,
                "source_object": m.source_object,
                "metric_expr": m.metric_expr,
                "trigger": m.trigger,
                "reconcile": m.reconcile,
                "manual_write": m.manual_write,
                "enforce_point": m.enforce_point,
                "notes": m.notes,
            }
            for m in DICTIONARY.metrics
        ],
        "cross_field_rules": [
            {"rule": r, "description": d} for r, d in DICTIONARY.cross_field_rules
        ],
        "db_constraints": [
            {"name": n, "definition": d} for n, d in DICTIONARY.db_constraints
        ],
        "integration_points": [
            {
                "key": p.key,
                "label": p.label,
                "kind": p.kind,
                "contract": p.contract,
                "owner_module": p.owner_module,
                "stub": p.stub,
                "notes": p.notes,
            }
            for p in DICTIONARY.integration_points
        ],
        "field_attributes_checklist": list(REQUIRED_FIELD_ATTRIBUTES),
    }
    return json.dumps(data, ensure_ascii=False, indent=2)


def export_field_table_markdown() -> str:
    """导出字段属性总表（Markdown）。"""
    head = ["字段", "中文名", "类型", "物理类型", "可空", "必填", "默认值", "写策略",
            "来源", "计算口径", "校验规则", "引用", "索引", "示例值", "敏感级别",
            "责任模块", "备注"]
    rows: List[List[str]] = []
    for f in DICTIONARY.all_fields():
        rows.append([
            f.name, f.label, f.type, f.sql_type,
            "是" if f.nullable else "否",
            "是" if f.required else "否",
            f.default, f.write_policy, f.source, f.computation, f.validation,
            f.refs, f.index, f.example, f.sensitivity, f.owner_module, f.notes,
        ])
    out = ["| " + " | ".join(head) + " |",
           "|" + "|".join(["---"] * len(head)) + "|"]
    for r in rows:
        out.append("| " + " | ".join(c.replace("|", "\\|") for c in r) + " |")
    return "\n".join(out) + "\n"


def export_field_table_csv() -> str:
    """导出字段属性总表（CSV）。"""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["字段", "中文名", "类型", "物理类型", "可空", "必填", "默认值",
                     "写策略", "来源", "计算口径", "校验规则", "引用", "索引",
                     "示例值", "敏感级别", "责任模块", "备注"])
    for f in DICTIONARY.all_fields():
        writer.writerow([
            f.name, f.label, f.type, f.sql_type,
            "是" if f.nullable else "否",
            "是" if f.required else "否",
            f.default, f.write_policy, f.source, f.computation, f.validation,
            f.refs, f.index, f.example, f.sensitivity, f.owner_module, f.notes,
        ])
    return buf.getvalue()


def export_enum_markdown(code: str) -> str:
    """导出单个枚举的 Markdown 表格。"""
    e = DICTIONARY.enums[code]
    out = [
        f"### {e.label}（{chr(96)}{e.code}{chr(96)}）",
        "",
        f"- 说明：{e.description}",
        f"- 默认值：{chr(96)}{e.default}{chr(96)}",
        f"- 写入范围：{e.writable_scope}",
        f"- 存储：{chr(96)}{e.storage}{chr(96)}",
        f"- 备注：{e.notes}",
        "",
        "| 取值 | 名称 | 说明 | 是否终态 | 自动流转触发 | 可人工选定 |",
        "|---|---|---|---|---|---|",
    ]
    for m in e.members:
        out.append(
            f"| {chr(96)}{m.code}{chr(96)} | {m.label} | {m.description} | "
            f"{'是' if m.terminal else '否'} | {m.auto_transition} | "
            f"{'是' if m.writable else '否'} |"
        )
    return "\n".join(out) + "\n"


def export_metrics_markdown() -> str:
    """导出系统计算字段清单。"""
    out = ["## 系统计算字段清单（不可手填）", ""]
    for m in DICTIONARY.metrics:
        out.extend([
            f"### {m.label}（{chr(96)}{m.field}{chr(96)}）",
            "",
            f"- 数据来源对象：{m.source_object}",
            f"- 计算口径：{chr(96)}{m.metric_expr}{chr(96)}",
            f"- 重算触发：{m.trigger}",
            f"- 对账兜底：{m.reconcile}",
            f"- **是否可人工填写：{m.manual_write}**",
            f"- 强制点：{m.enforce_point}",
            f"- 备注：{m.notes}",
            "",
        ])
    return "\n".join(out)


def export_cross_rules_markdown() -> str:
    out = ["## 跨字段校验规则", "", "| 规则 | 说明 |", "|---|---|"]
    for rule, desc in DICTIONARY.cross_field_rules:
        out.append(f"| {chr(96)}{rule}{chr(96)} | {desc} |")
    return "\n".join(out) + "\n"


def export_constraints_markdown() -> str:
    out = ["## 数据库约束", "", "| 名称 | 定义 |", "|---|---|"]
    for name, ddl in DICTIONARY.db_constraints:
        out.append(f"| {chr(96)}{name}{chr(96)} | {chr(96)}{ddl}{chr(96)} |")
    return "\n".join(out) + "\n"


def export_integration_markdown() -> str:
    out = ["## 对接点（依赖其它工单，本单提供接口桩）", "",
           "| 对接点 | 类型 | 契约 | 责任工单 | 本单桩 | 说明 |",
           "|---|---|---|---|---|---|"]
    for p in DICTIONARY.integration_points:
        out.append(
            f"| {p.label}（{chr(96)}{p.key}{chr(96)}） | {p.kind} | {chr(96)}{p.contract}{chr(96)} | "
            f"{p.owner_module} | {chr(96)}{p.stub}{chr(96)} | {p.notes} |"
        )
    return "\n".join(out) + "\n"


def export_summary() -> Dict[str, object]:
    """给出可被机器读取的汇总数字（正文里的数字必须来自这里，不能手写）。"""
    computed = [f for f in DICTIONARY.all_fields() if f.write_policy == SYSTEM_COMPUTED]
    return {
        "object": DICTIONARY.object_label,
        "field_total": len(DICTIONARY.all_fields()),
        "common_column_total": len(DICTIONARY.common_columns),
        "business_field_total": len(DICTIONARY.business_fields),
        "enum_total": len(DICTIONARY.enums),
        "event_status_count": len(DICTIONARY.enums["event_status"].members),
        "event_type_count": len(DICTIONARY.enums["event_type"].members),
        "system_computed_field_total": len(computed),
        "system_computed_fields": [f.name for f in computed],
        "metric_rule_total": len(DICTIONARY.metrics),
        "cross_field_rule_total": len(DICTIONARY.cross_field_rules),
        "db_constraint_total": len(DICTIONARY.db_constraints),
        "integration_point_total": len(DICTIONARY.integration_points),
        "field_attribute_count": len(REQUIRED_FIELD_ATTRIBUTES),
    }
