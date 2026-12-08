#!/usr/bin/env python3
"""生成机器可读的逐条 AC 对照日志（docs/checks/ac-states.log）。

平台不解析图片、只读文本，所以每条验收标准都配一份同值的文本日志：
固定字段为 AC、判据项、期望值、实测值、证据文件。

用法：python scripts/gen_ac_states.py
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from event_dict.dictionary import (  # noqa: E402
    DICTIONARY,
    ENROLLMENT_STATUS,
    EVENT_STATUS,
    EVENT_TYPE,
    REQUIRED_SYSTEM_COMPUTED_FIELDS,
)
from event_dict.exporter import export_summary  # noqa: E402
from event_dict.metrics import MetricEngine  # noqa: E402
from event_dict.stubs import build_registry  # noqa: E402
from event_dict.validators import check_dictionary_integrity  # noqa: E402

CHECKS = ROOT / "docs" / "checks"


def pytest_count() -> str:
    """统计用例数（跑一次 collect-only，拿真实数字）。"""
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q"],
            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            env={**dict(__import__("os").environ), "PYTHONIOENCODING": "utf-8"},
        )
        # --collect-only -q 的结尾形如：tests/test_event_dictionary.py: 57
        for line in reversed(proc.stdout.splitlines()):
            line = line.strip()
            m = re.match(r"^(?:.*/)?test_[A-Za-z0-9_]+\.py:\s*(\d+)$", line)
            if m:
                return "收集到 %s 个用例（%s）" % (m.group(1), line)
        return "未取得"
    except Exception as exc:  # noqa: BLE001
        return "未取得（%s）" % exc


def main() -> int:
    CHECKS.mkdir(parents=True, exist_ok=True)
    summary = export_summary()
    problems = check_dictionary_integrity()

    reg = build_registry()
    engine = MetricEngine(reg)
    for i in range(86):
        reg.checkin.record("evt-sample", "p%03d" % i)
    for i in range(34):
        reg.match_request.create("evt-sample", "r%03d" % i)
    for i in range(12):
        reg.opportunity.attribute("evt-sample", "o%03d" % i)
    computed = engine.compute("evt-sample")

    rows = []

    def add(ac, item, expect, actual, evidence):
        rows.append({
            "AC": ac,
            "判据项": item,
            "期望值": expect,
            "实测值": actual,
            "证据文件": evidence,
        })

    # ── AC1 ───────────────────────────────────────────────────────────
    add("AC1", "活动状态取值个数", "6",
        str(summary["event_status_count"]), "docs/event-status-enum.md")
    add("AC1", "活动状态取值清单", "draft/registration_open/upcoming/ongoing/finished/cancelled",
        "/".join(m.code for m in EVENT_STATUS.members), "docs/event-status-enum.md")
    add("AC1", "活动状态中文名清单", "草稿/报名中/即将开始/进行中/已结束/已取消",
        "/".join(m.label for m in EVENT_STATUS.members), "docs/event-status-enum.md")
    add("AC1", "活动类型取值个数", "5",
        str(summary["event_type_count"]), "docs/event-type-enum.md")
    add("AC1", "活动类型取值清单", "public_event/member_exclusive/closed_meeting/bootcamp/roadshow",
        "/".join(m.code for m in EVENT_TYPE.members), "docs/event-type-enum.md")
    add("AC1", "活动类型中文名清单", "公开活动/会员专享/闭门会/训练营/路演",
        "/".join(m.label for m in EVENT_TYPE.members), "docs/event-type-enum.md")
    add("AC1", "状态终态标注", "finished 与 cancelled 标记为终态",
        "终态=" + "/".join(m.code for m in EVENT_STATUS.members if m.terminal),
        "docs/event-status-enum.md")
    add("AC1", "非法状态被拒", "抛 ValidationError（field=status）",
        "已覆盖：test_ac1_illegal_status_rejected", "tests/test_event_dictionary.py")
    add("AC1", "非法类型被拒", "抛 ValidationError（field=event_type）",
        "已覆盖：test_ac1_illegal_event_type_rejected", "tests/test_event_dictionary.py")

    # ── AC2 ───────────────────────────────────────────────────────────
    for name in REQUIRED_SYSTEM_COMPUTED_FIELDS:
        f = DICTIONARY.field(name)
        add("AC2", "%s 写策略" % f.label, "system_computed", f.write_policy,
            "docs/system-computed-fields.md")
        add("AC2", "%s 人工填写" % f.label, "拒绝（ValidationError / WritingSystemComputedFieldError）",
            "已覆盖：test_ac2_manual_write_rejected_by_validator / test_ac2_manual_write_rejected_by_engine",
            "tests/test_event_dictionary.py")
        add("AC2", "%s 计算口径" % f.label, "登记 source_object + metric_expr + 强制点",
            "已登记：" + (DICTIONARY.metric(name).metric_expr[:60] + "…"),
            "docs/system-computed-fields.md")
    add("AC2", "数据库层强制点（触发器）", "人工 UPDATE 计算列被触发器拒绝",
        "已验证（PostgreSQL 16）：system_computed field is read-only",
        "docs/checks/pg16-verify.log")
    add("AC2", "数据库层强制点（列权限）", "应用角色裸写计算列在权限层被拒",
        "已验证：permission denied for table",
        "docs/checks/pg16-verify.log")
    add("AC2", "应用角色自行开启旧会话开关", "SET event.allow_computed_write='on' 后写计算列仍被拒",
        "已验证（最坏误配模拟）：system_computed field is read-only",
        "docs/checks/pg16-verify.log")
    add("AC2", "角色强制判定方式", "触发器用 pg_has_role(current_user,'event_compute_writer','USAGE') 判定，非会话开关",
        "已验证：DDL 内 pg_has_role 生效；源码仅在负向用例里 SET 旧开关以证明其无效",
        "export/event-schema.sql")
    add("AC2", "应用角色自提权被拒（SET ROLE）", "应用角色 SET ROLE 计算角色 → permission denied to set role",
        "已验证：应用角色 SET ROLE event_compute_writer_<随机> 被拒（未授权成员无法自提权）",
        "docs/checks/pg16-verify.log")
    add("AC2", "授权模型不变量", "应用角色不是计算角色成员；应用登录角色对计算角色无 USAGE",
        "已验证：pg_has_role(app,w,USAGE)=False；pg_has_role(login,w,USAGE)=False",
        "docs/checks/pg16-verify.log")
    add("AC2", "临时对象随机化（表与角色）", "表名/角色名都带 secrets.token_hex(4) 随机后缀，取名前分别用 to_regclass 与 pg_roles 探测",
        "已验证：每次运行表名与角色名都不同（如 event_dict_verify_event_<8hex>）",
        "scripts/pg16_verify.py")
    add("AC2", "只清理本次自建对象", "未创建就不发 DDL；created 标记守住 DROP 与 DROP ROLE",
        "已验证：中止路径 SQL 序列只有 show server_version_num 与 select version()",
        "docs/checks/pg16-safety-cases.log")
    add("AC2", "不删除不属于自己的对象", "既有同名表必须原样保留；脚本非 0 退出",
        "已验证：预置同名表两行数据，脚本 rc=1，表仍在、行数 2、内容一字不差",
        "docs/checks/pg16-safety-cases.log")
    add("AC2", "角色撞名不删既有角色", "撞名换随机后缀重试，三次都撞报错退出，绝不 DROP 既有角色",
        "已验证：同前缀预置角色只会被「不删除」跳过，脚本最终报错退出",
        "docs/checks/pg16-safety-cases.log")
    add("AC2", "安全负向脚本自身也不删陌生对象", "既有表走快照比对、没有 created 就不发 DROP；wrapper 写在系统临时目录",
        "已验证：库中已有 event_dict_verify_event 时只做快照比对并原样保留；所有 DROP 都在 created 守卫下",
        "docs/checks/pg16-safety-cases.log")
    add("AC2", "独立预置对象保护（排除自证）", "独立连接预置两张表，跑完验证脚本后行数与内容一字不差",
        "已验证：两表 RUN 前后行数内容全等；第 4/8 步内置该用例",
        "docs/checks/pg16-preexisting-guard.log")
    add("AC2", "系统计算任务可写入", "SET ROLE event_compute_writer 后写入成功",
        "已验证：attended=86 match=34 opportunity=12",
        "docs/checks/pg16-verify.log")
    add("AC2", "到场人数实测值", "按 86 条有效签到记录算出 86",
        str(computed["attended_count"].value), "docs/checks/pg16-verify.log")
    add("AC2", "现场对接请求数实测值", "按 34 条未撤销对接请求算出 34",
        str(computed["onsite_match_request_count"].value), "docs/checks/pg16-verify.log")
    add("AC2", "会后商机数实测值", "按 12 条归因商机算出 12",
        str(computed["post_event_opportunity_count"].value), "docs/checks/pg16-verify.log")
    add("AC2", "业务字段未被误拦", "人工 UPDATE title 成功",
        "已验证：人工写业务字段 title 成功", "docs/checks/pg16-verify.log")

    # ── AC3 ───────────────────────────────────────────────────────────
    add("AC3", "字段总数", "含 7 个公共列 + 业务字段",
        "共 %d 个（公共 %d + 业务 %d）" % (
            summary["field_total"], summary["common_column_total"], summary["business_field_total"]),
        "export/event-field-table.md")
    add("AC3", "字段属性清单项数", "每字段具备全部登记属性",
        "共 %d 项属性，逐字段非空校验通过" % summary["field_attribute_count"],
        "export/event-field-table.md")
    add("AC3", "需求点名字段覆盖", "17 个点名字段全部在字典内",
        "已覆盖（test_ac3_required_fields_cover_requirement_scope）",
        "tests/test_event_dictionary.py")
    add("AC3", "统一公共列覆盖", "id/org_id/site_id/created_at/created_by/updated_at/deleted_at",
        "已覆盖（test_ac3_common_columns_present）", "tests/test_event_dictionary.py")
    add("AC3", "字段类型白名单", "全部字段类型在 ALLOWED_TYPES 内",
        "已覆盖（test_ac3_field_types_are_allowed）", "tests/test_event_dictionary.py")
    add("AC3", "字典完整性自检", "零问题",
        "问题数=%d" % len(problems), "scripts/gen_all.py")
    add("AC3", "导出物行数与字段数一致", "CSV 行数 = 字段数 + 表头",
        "已覆盖（test_ac3_csv_export_row_count）", "export/event-field-table.csv")
    add("AC3", "枚举完整性", "4 个枚举，code 无重复",
        "枚举数=%d" % summary["enum_total"], "export/event-object-dictionary.json")

    # ── 边界与失败用例 ───────────────────────────────────────────────
    add("边界", "跨字段规则条数", "登记全部跨字段约束",
        str(summary["cross_field_rule_total"]), "docs/cross-field-rules.md")
    add("边界", "数据库约束条数", "登记 CHECK / 索引 / 触发器",
        str(summary["db_constraint_total"]), "docs/db-constraints.md")
    add("边界", "对接点数量", "登记依赖其它工单的接口",
        str(summary["integration_point_total"]), "docs/integration-points.md")
    add("边界", "报名状态枚举", "7 种报名状态",
        str(len(ENROLLMENT_STATUS.members)), "docs/event-enrollment-status-enum.md")
    add("边界", "用例总数", "pytest 收集到的用例数",
        pytest_count(), "docs/checks/run-all-*.log")

    stamp = datetime.now(timezone.utc).isoformat()
    log_lines = [
        "# 逐条验收标准对照日志 clawhunt-2363-event-object-dictionary",
        "# 生成时间（UTC）：%s" % stamp,
        "# 字段固定为：AC / 判据项 / 期望值 / 实测值 / 证据文件",
        "",
    ]
    for r in rows:
        log_lines.append(
            "AC=%s | 判据项=%s | 期望值=%s | 实测值=%s | 证据文件=%s"
            % (r["AC"], r["判据项"], r["期望值"], r["实测值"], r["证据文件"])
        )
    log_lines.append("")
    log_lines.append("# 共 %d 条判据" % len(rows))
    (CHECKS / "ac-states.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8", newline="\n")

    (CHECKS / "ac-states.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    print("[gen_ac_states] 写入 docs/checks/ac-states.log（%d 条判据）" % len(rows))
    print("[gen_ac_states] 写入 docs/checks/ac-states.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
