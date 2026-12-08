#!/usr/bin/env python3
"""生成全部导出物：JSON / Markdown / CSV / SQL。

用法：
    python scripts/gen_all.py            # 生成到 export/ 与 docs/
    python scripts/gen_all.py --check    # 只校验现有导出物是否与字典一致（CI 用）

导出物全部由字段字典生成，不手工维护；--check 在字典与导出物不一致时退出码非 0。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from event_dict.dictionary import DICTIONARY  # noqa: E402
from event_dict.exporter import (  # noqa: E402
    export_constraints_markdown,
    export_cross_rules_markdown,
    export_enum_markdown,
    export_field_table_csv,
    export_field_table_markdown,
    export_integration_markdown,
    export_json,
    export_metrics_markdown,
    export_summary,
)
from event_dict.sql import render_full_ddl  # noqa: E402
from event_dict.validators import check_dictionary_integrity  # noqa: E402

EXPORT_DIR = ROOT / "export"
DOCS_DIR = ROOT / "docs"


def build_outputs() -> dict:
    """返回 {相对路径: 内容}。"""
    summary = export_summary()
    out = {
        "export/event-object-dictionary.json": export_json() + "\n",
        "export/event-field-table.csv": export_field_table_csv(),
        "export/event-field-table.md": export_field_table_markdown(),
        "export/event-schema.sql": render_full_ddl(),
        "export/summary.json": json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        "docs/event-status-enum.md": export_enum_markdown("event_status"),
        "docs/event-type-enum.md": export_enum_markdown("event_type"),
        "docs/event-speaker-role-enum.md": export_enum_markdown("speaker_role"),
        "docs/event-enrollment-status-enum.md": export_enum_markdown("enrollment_status"),
        "docs/system-computed-fields.md": export_metrics_markdown(),
        "docs/cross-field-rules.md": export_cross_rules_markdown(),
        "docs/db-constraints.md": export_constraints_markdown(),
        "docs/integration-points.md": export_integration_markdown(),
    }
    return out


def write_outputs() -> int:
    outputs = build_outputs()
    problems = check_dictionary_integrity()
    if problems:
        print("[gen_all] 字典完整性自检未通过：", file=sys.stderr)
        for p in problems:
            print("  - " + p, file=sys.stderr)
        return 1
    for rel, content in outputs.items():
        target = ROOT / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        print(f"[gen_all] 写入 {rel} ({len(content)} 字符)")
    print(f"[gen_all] 完成，共 {len(outputs)} 个导出物")
    return 0


def check_outputs() -> int:
    """校验磁盘上的导出物与字典当前状态一致。"""
    outputs = build_outputs()
    bad = 0
    for rel, expected in outputs.items():
        target = ROOT / rel
        if not target.exists():
            print(f"[gen_all][check] 缺失：{rel}", file=sys.stderr)
            bad += 1
            continue
        actual = target.read_text(encoding="utf-8")
        if actual != expected:
            print(f"[gen_all][check] 不一致：{rel}", file=sys.stderr)
            bad += 1
        else:
            print(f"[gen_all][check] 一致：{rel}")
    if bad:
        print(f"[gen_all][check] 共 {bad} 个导出物与字典不一致，请重新运行 python scripts/gen_all.py",
              file=sys.stderr)
        return 1
    print("[gen_all][check] 全部导出物与字典一致")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="生成活动对象字段字典的导出物")
    ap.add_argument("--check", action="store_true", help="只校验一致性，不写文件")
    args = ap.parse_args()
    if args.check:
        return check_outputs()
    return write_outputs()


if __name__ == "__main__":
    raise SystemExit(main())
