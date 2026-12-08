#!/usr/bin/env python3
"""把字典渲染成静态 HTML 预览页（用于出图取证）。

用法：
    python scripts/render_html.py
    # 产物：docs/checks/preview.html 及三个分节页

预览页只读本地导出的 JSON，不请求任何外部资源，可离线打开。
每个分节页只含一节内容，便于逐节截图取证。
"""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from event_dict.exporter import export_summary  # noqa: E402

CHECKS = ROOT / "docs" / "checks"

CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body {
  margin: 0; padding: 32px 40px;
  font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", sans-serif;
  color: #1f2329; background: #ffffff; line-height: 1.6;
}
h1 { font-size: 26px; margin: 0 0 6px; }
h2 { font-size: 19px; margin: 26px 0 10px; padding-bottom: 6px; border-bottom: 2px solid #2b6cb0; }
.sub { color: #6b7280; font-size: 13px; margin-bottom: 22px; }
table { border-collapse: collapse; width: 100%; margin-bottom: 18px; font-size: 13px; }
th, td { border: 1px solid #d8dde3; padding: 6px 9px; text-align: left; vertical-align: top; }
th { background: #eef3f9; font-weight: 600; white-space: nowrap; }
tbody tr:nth-child(even) { background: #fafbfc; }
code { font-family: Consolas, "Courier New", monospace; background: #f2f4f7; padding: 1px 5px; border-radius: 3px; font-size: 12px; }
.cards { display: flex; flex-wrap: wrap; gap: 12px; margin-bottom: 22px; }
.card { border: 1px solid #d8dde3; border-radius: 8px; padding: 12px 16px; min-width: 150px; background: #fbfcfe; }
.card .n { font-size: 26px; font-weight: 700; color: #2b6cb0; }
.card .t { font-size: 12px; color: #6b7280; margin-top: 2px; }
.badge { display: inline-block; padding: 1px 8px; border-radius: 10px; font-size: 11px; }
.badge.sc { background: #fde8e8; color: #b02a2a; border: 1px solid #f5c2c2; }
.badge.man { background: #e6f4ea; color: #1e7e34; border: 1px solid #b7dfc4; }
.badge.sys { background: #e8eefb; color: #1f4f9c; border: 1px solid #c2d3f4; }
.mono { font-family: Consolas, "Courier New", monospace; font-size: 12px; }
"""

POLICY_CLASS = {
    "system_computed": "sc",
    "manual": "man",
    "system_default": "sys",
    "immutable": "sys",
}

FIELD_COLUMNS = [
    "name", "label", "type", "sql_type", "nullable", "required", "default",
    "write_policy", "source", "computation", "validation", "refs", "index",
    "example", "sensitivity", "owner_module", "notes",
]
FIELD_HEADERS = [
    "name", "中文名", "type", "sql_type", "可空", "必填", "默认值", "写策略",
    "来源", "计算口径", "校验规则", "引用", "索引", "示例值", "敏感级别",
    "责任模块", "备注",
]


def esc(x) -> str:
    return html.escape(str(x))


def card(value, title) -> str:
    return (
        '<div class="card"><div class="n">%s</div><div class="t">%s</div></div>'
        % (esc(value), esc(title))
    )


def sec_overview(summary) -> list:
    out = ['<div class="cards">']
    out.append(card(summary["field_total"], "字段总数"))
    out.append(card(summary["event_status_count"], "活动状态取值"))
    out.append(card(summary["event_type_count"], "活动类型取值"))
    out.append(card(summary["system_computed_field_total"], "系统计算字段"))
    out.append(card(summary["field_attribute_count"], "字段属性项数"))
    out.append(card(summary["cross_field_rule_total"], "跨字段规则"))
    out.append(card(summary["db_constraint_total"], "数据库约束"))
    out.append(card(summary["integration_point_total"], "对接点"))
    out.append("</div>")
    return out


def sec_enums(data) -> list:
    out = []
    for code, label in (
        ("event_status", "活动状态枚举（6 个）"),
        ("event_type", "活动类型枚举（5 种）"),
    ):
        e = data["enums"][code]
        out.append("<h2>%s</h2>" % esc(label))
        out.append(
            '<table><thead><tr><th>取值</th><th>名称</th><th>说明</th>'
            "<th>终态</th><th>自动流转触发</th></tr></thead><tbody>"
        )
        for m in e["members"]:
            out.append(
                "<tr><td><code>%s</code></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                % (esc(m["code"]), esc(m["label"]), esc(m["description"]),
                   "是" if m["terminal"] else "否", esc(m["auto_transition"]))
            )
        out.append("</tbody></table>")
    return out


def sec_computed(data) -> list:
    out = ["<h2>系统计算字段清单（不可手填）</h2>"]
    out.append(
        '<table><thead><tr><th>字段</th><th>名称</th><th>来源对象</th>'
        "<th>是否可人工填写</th><th>强制点</th></tr></thead><tbody>"
    )
    for m in data["system_computed_fields"]:
        out.append(
            '<tr><td><code>%s</code></td><td>%s</td><td>%s</td>'
            '<td><span class="badge sc">不允许</span></td><td class="mono">%s</td></tr>'
            % (esc(m["field"]), esc(m["label"]), esc(m["source_object"]),
               esc(m["enforce_point"])[:200])
        )
    out.append("</tbody></table>")
    return out


def sec_fields(data) -> list:
    out = ["<h2>字段属性总表</h2>"]
    out.append("<table><thead><tr>")
    for h in FIELD_HEADERS:
        out.append("<th>%s</th>" % esc(h))
    out.append("</tr></thead><tbody>")
    for f in data["common_columns"] + data["business_fields"]:
        out.append("<tr>")
        for c in FIELD_COLUMNS:
            v = f.get(c)
            if c == "write_policy":
                out.append('<td><span class="badge %s">%s</span></td>'
                           % (POLICY_CLASS.get(v, "sys"), esc(v)))
            elif c == "name":
                out.append("<td><code>%s</code></td>" % esc(v))
            else:
                out.append("<td>%s</td>" % esc(v))
        out.append("</tr>")
    out.append("</tbody></table>")
    return out


SECTIONS = {
    "all": ("preview.html", ["overview", "enums", "computed", "fields"]),
    "enums": ("preview-enums.html", ["enums"]),
    "computed": ("preview-computed.html", ["computed"]),
    "fields": ("preview-fields.html", ["fields"]),
}


def build(section: str = "all") -> str:
    summary = export_summary()
    data = json.loads(
        (ROOT / "export" / "event-object-dictionary.json").read_text(encoding="utf-8")
    )
    parts = [
        "<!DOCTYPE html>",
        '<html lang="zh-CN"><head><meta charset="utf-8">',
        "<title>活动对象字段字典 预览</title>",
        "<style>%s</style>" % CSS,
        "</head><body>",
        "<h1>活动对象字段字典 · 预览</h1>",
        '<div class="sub">工单 2363 /【S1-DD-012】会员空间平台 · 活动对象字段字典 · '
        "对象 <code>event</code> · 本页由 <code>scripts/render_html.py</code> 从 "
        "<code>src/event_dict/dictionary.py</code> 生成</div>",
    ]
    builders = {
        "overview": lambda: sec_overview(summary),
        "enums": lambda: sec_enums(data),
        "computed": lambda: sec_computed(data),
        "fields": lambda: sec_fields(data),
    }
    for name in SECTIONS[section][1]:
        parts.extend(builders[name]())
    parts.append("</body></html>")
    return "\n".join(parts)


def main() -> int:
    CHECKS.mkdir(parents=True, exist_ok=True)
    for section, (name, _parts) in SECTIONS.items():
        out = CHECKS / name
        out.write_text(build(section), encoding="utf-8", newline="\n")
        print("[render_html] 写入 %s" % out.relative_to(ROOT).as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
