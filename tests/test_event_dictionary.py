"""验收标准的逐条用例。

用例编号与验收标准一一对应：
- AC1_*：验收标准 1「状态 6 个、类型 5 种都有定义」
- AC2_*：验收标准 2「到场人数、现场对接请求数、会后商机数注明由系统计算、不可手填」
- AC3_*：验收标准 3「字段属性完整」
- EXT_*  ：边界与失败用例（跨字段规则、状态机、脏数据）
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from event_dict.dictionary import (
    DICTIONARY,
    ENROLLMENT_STATUS,
    EVENT_STATUS,
    EVENT_TYPE,
    REQUIRED_SYSTEM_COMPUTED_FIELDS,
)
from event_dict.exporter import (
    export_field_table_csv,
    export_field_table_markdown,
    export_json,
    export_summary,
)
from event_dict.metrics import MetricEngine
from event_dict.model import REQUIRED_FIELD_ATTRIBUTES, SYSTEM_COMPUTED
from event_dict.sql import render_full_ddl
from event_dict.stubs import build_registry
from event_dict.validators import (
    ALLOWED_MANUAL_TRANSITIONS,
    ValidationError,
    WritingSystemComputedFieldError,
    assert_transition_allowed,
    check_dictionary_integrity,
    next_status_by_clock,
    validate_event_payload,
)

NOW = datetime(2026, 3, 1, 9, 0, tzinfo=timezone.utc)


def base_payload(**overrides):
    payload = {
        "title": "2026 春季产业协同供需对接会",
        "event_type": "public_event",
        "topic_tags": ["智能制造", "供应链协同"],
        "starts_at": (NOW + timedelta(days=7)).isoformat(),
        "ends_at": (NOW + timedelta(days=7, hours=4)).isoformat(),
        "site_unit_id": "2f8d4c6a-7e15-4b93-8d2f-9c1e3a5b7d8f",
        "capacity": 120,
        "require_approval": False,
        "allow_waitlist": True,
        "registration_deadline": (NOW + timedelta(days=5)).isoformat(),
        "registration_opened_at": (NOW + timedelta(days=1)).isoformat(),
        "speakers": [{"name": "示例讲师甲", "role": "speaker", "org_name": "示例智能科技"}],
        "cover_image_url": "https://media.example-space.com/events/2026-spring-cover.png",
        "status": "draft",
        "owner_id": "7e6d5c4b-3a29-4818-b7c6-5d4e3f2a1b0c",
        "timezone": "Asia/Shanghai",
    }
    payload.update(overrides)
    return payload


# ══════════════════════════════════════════════════════════════════════════
# 验收标准 1：状态 6 个、类型 5 种都有定义
# ══════════════════════════════════════════════════════════════════════════

def test_ac1_status_has_six_defined_members():
    """AC1：活动状态恰好 6 个，且每个都有 code/中文名/说明。"""
    assert len(EVENT_STATUS.members) == 6
    codes = [m.code for m in EVENT_STATUS.members]
    assert codes == ["draft", "registration_open", "upcoming", "ongoing", "finished", "cancelled"]
    for m in EVENT_STATUS.members:
        assert m.code.strip()
        assert m.label.strip()
        assert m.description.strip()


def test_ac1_status_covers_required_labels():
    """AC1：需求原文点名的 6 个状态名称全部有定义。"""
    labels = {m.label for m in EVENT_STATUS.members}
    assert labels == {"草稿", "报名中", "即将开始", "进行中", "已结束", "已取消"}


def test_ac1_event_type_has_five_defined_members():
    """AC1：活动类型恰好 5 种，且每个都有 code/中文名/说明。"""
    assert len(EVENT_TYPE.members) == 5
    codes = [m.code for m in EVENT_TYPE.members]
    assert codes == ["public_event", "member_exclusive", "closed_meeting", "bootcamp", "roadshow"]
    for m in EVENT_TYPE.members:
        assert m.code.strip()
        assert m.label.strip()
        assert m.description.strip()


def test_ac1_event_type_covers_required_labels():
    """AC1：需求原文点名的 5 种类型名称全部有定义。"""
    labels = {m.label for m in EVENT_TYPE.members}
    assert labels == {"公开活动", "会员专享", "闭门会", "训练营", "路演"}


def test_ac1_enum_terminal_states_declared():
    """AC1：终态（已结束 / 已取消）被显式标注。"""
    terminal = {m.code for m in EVENT_STATUS.members if m.terminal}
    assert terminal == {"finished", "cancelled"}


def test_ac1_illegal_status_rejected():
    """AC1 反向用例：非法状态取值被拒绝。"""
    with pytest.raises(ValidationError) as exc:
        validate_event_payload(base_payload(status="archived"), now=NOW)
    assert exc.value.field == "status"


def test_ac1_illegal_event_type_rejected():
    """AC1 反向用例：非法活动类型被拒绝。"""
    with pytest.raises(ValidationError) as exc:
        validate_event_payload(base_payload(event_type="webinar"), now=NOW)
    assert exc.value.field == "event_type"


def test_ac1_status_machine_covers_all_six_states():
    """AC1：状态机的允许流转表覆盖全部 6 个状态。"""
    assert set(ALLOWED_MANUAL_TRANSITIONS) == {m.code for m in EVENT_STATUS.members}


# ══════════════════════════════════════════════════════════════════════════
# 验收标准 2：三个指标由系统计算、不可手填
# ══════════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("field_name", list(REQUIRED_SYSTEM_COMPUTED_FIELDS))
def test_ac2_three_metrics_marked_system_computed(field_name):
    """AC2：三个指标字段的写策略为 system_computed。"""
    f = DICTIONARY.field(field_name)
    assert f.write_policy == SYSTEM_COMPUTED
    assert f.is_system_computed


@pytest.mark.parametrize("field_name", list(REQUIRED_SYSTEM_COMPUTED_FIELDS))
def test_ac2_manual_write_rejected_by_validator(field_name):
    """AC2：人工填写三个指标时校验器直接拒绝（API 层强制点）。"""
    with pytest.raises(WritingSystemComputedFieldError) as exc:
        validate_event_payload(base_payload(**{field_name: 999}), now=NOW)
    assert exc.value.field == field_name


@pytest.mark.parametrize("field_name", list(REQUIRED_SYSTEM_COMPUTED_FIELDS))
def test_ac2_manual_write_rejected_by_engine(field_name):
    """AC2：系统计算引擎在写入前拦截人工填写的三个指标。"""
    engine = MetricEngine(build_registry())
    with pytest.raises(WritingSystemComputedFieldError):
        engine.apply_computed_metrics("evt-1", {field_name: 42})


@pytest.mark.parametrize("field_name", list(REQUIRED_SYSTEM_COMPUTED_FIELDS))
def test_ac2_metric_rule_declares_no_manual_write(field_name):
    """AC2：计算口径清单明确写明「不允许人工填写」并给出强制点。"""
    rule = DICTIONARY.metric(field_name)
    assert "不允许" in rule.manual_write
    assert rule.enforce_point.strip()
    assert rule.metric_expr.strip()


def test_ac2_attended_count_computed_from_checkin_records():
    """AC2：到场人数由签到记录算出，不是手填。"""
    reg = build_registry()
    engine = MetricEngine(reg)
    for i in range(5):
        reg.checkin.record("evt-1", f"person-{i}")
    assert engine.compute_attended_count("evt-1") == 5
    # 撤销一条签到后重算，数量随之下降
    reg.checkin.revoke("evt-1", "person-0")
    assert engine.compute_attended_count("evt-1") == 4


def test_ac2_onsite_match_request_count_computed_from_requests():
    """AC2：现场对接请求数由对接请求记录算出。"""
    reg = build_registry()
    engine = MetricEngine(reg)
    for i in range(3):
        reg.match_request.create("evt-1", f"req-{i}")
    assert engine.compute_onsite_match_request_count("evt-1") == 3
    reg.match_request.revoke("evt-1", "req-0")
    assert engine.compute_onsite_match_request_count("evt-1") == 2


def test_ac2_post_event_opportunity_count_computed_from_opportunities():
    """AC2：会后商机数由 CRM 商机归因算出。"""
    reg = build_registry()
    engine = MetricEngine(reg)
    reg.opportunity.attribute("evt-1", "opp-1")
    reg.opportunity.attribute("evt-1", "opp-2")
    assert engine.compute_post_event_opportunity_count("evt-1") == 2


def test_ac2_engine_overwrites_manual_value_with_computed():
    """AC2：走正常写入路径时，三个指标由系统值覆盖。"""
    reg = build_registry()
    engine = MetricEngine(reg)
    reg.checkin.record("evt-1", "p1")
    reg.match_request.create("evt-1", "r1")
    reg.opportunity.attribute("evt-1", "o1")
    out = engine.apply_computed_metrics("evt-1", {"title": "示例活动"})
    assert out["attended_count"] == 1
    assert out["onsite_match_request_count"] == 1
    assert out["post_event_opportunity_count"] == 1


def test_ac2_database_trigger_blocks_manual_write():
    """AC2：DDL 里生成了禁止人工写计算列的触发器（数据库层强制点）。"""
    ddl = render_full_ddl()
    assert "trg_event_reject_computed_write" in ddl
    assert "system_computed field is read-only" in ddl
    for col in REQUIRED_SYSTEM_COMPUTED_FIELDS:
        assert col in ddl


def test_ac2_trigger_uses_role_not_session_flag():
    """AC2：触发器用角色隶属（pg_has_role）判定，不含任何会话开关。"""
    ddl = render_full_ddl()
    assert "pg_has_role(current_user" in ddl
    assert "event_compute_writer" in ddl
    # 不再出现旧版的会话级开关
    assert "allow_computed_write" not in ddl
    assert "current_setting" not in ddl


def test_ac2_ddl_declares_two_nologin_roles():
    """AC2：DDL 声明两个 NOLOGIN 角色：计算任务专用与应用连接专用。"""
    ddl = render_full_ddl()
    assert "CREATE ROLE event_compute_writer NOLOGIN" in ddl
    assert "CREATE ROLE event_app_role NOLOGIN" in ddl
    # 幂等：用 NOT EXISTS 守卫
    assert "IF NOT EXISTS (SELECT 1 FROM pg_roles" in ddl


def test_ac2_ddl_grants_app_role_no_update_on_computed_columns():
    """AC2：应用角色对计算列无 UPDATE 权限（列级最小授权）。"""
    ddl = render_full_ddl()
    assert "GRANT SELECT, INSERT ON event TO event_app_role;" in ddl
    # 应用角色的 UPDATE 授权里不得包含三个计算列
    update_line = [ln for ln in ddl.splitlines()
                   if ln.startswith("GRANT UPDATE (") and "event_app_role" in ln][0]
    for col in REQUIRED_SYSTEM_COMPUTED_FIELDS:
        assert '"%s"' % col not in update_line


def test_ac2_ddl_grants_compute_role_full_update():
    """AC2：计算任务角色被授予整表 UPDATE（含计算列）。"""
    ddl = render_full_ddl()
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON event TO event_compute_writer;" in ddl


def test_ac2_no_session_flag_anywhere_in_source():
    """AC2：整个包源码里不再存在旧版会话开关的痕迹。"""
    import event_dict.sql as sqlmod
    import event_dict.metrics as metrics_mod
    for mod in (sqlmod, metrics_mod):
        src = open(mod.__file__, encoding="utf-8").read()
        assert "allow_computed_write" not in src
        assert "SET LOCAL" not in src


def test_ac2_verify_script_randomises_temp_roles():
    """第三轮安全：验证脚本的临时角色名必须随机，且建角色前查 pg_roles 处理碰撞。"""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "scripts" / "pg16_verify.py")
    text = src.read_text(encoding="utf-8")
    assert "secrets.token_hex" in text, "临时角色名必须用随机后缀，不能可预测"
    assert "FROM pg_roles WHERE rolname" in text, "建角色前必须查重，处理同名残留"
    assert "REVOKE" in text and "DROP ROLE IF EXISTS" in text, "清理必须先 REVOKE 再 DROP"
    # 旧的固定后缀不得残留
    assert "_v2363" not in text, "不得再使用可预测的固定角色后缀"


def test_ac2_verify_script_has_self_escalation_negative_case():
    """第三轮安全：必须有「应用角色 SET ROLE 计算角色被拒」的真实负向用例。"""
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "scripts" /             "pg16_verify.py").read_text(encoding="utf-8")
    assert "SET SESSION AUTHORIZATION" in text
    assert "SET ROLE " in text
    assert "permission denied" in text or "自提权" in text
    assert "pg_has_role" in text, "必须断言应用侧不是计算角色成员这层不变量"


def test_ac2_readme_discloses_set_role_and_trust_boundary():
    """第三轮安全：README 必须披露 SET ROLE 语义、成员不变量与 DBA 信任边界。"""
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    for needle in ("SET ROLE", "成员", "信任边界", "superuser"):
        assert needle in text, "README 缺少安全披露：" + needle


def test_ac2_json_export_declares_system_computed():
    """AC2：JSON 导出里三个指标带 manual_write 声明。"""
    import json
    data = json.loads(export_json())
    names = {m["field"] for m in data["system_computed_fields"]}
    assert set(REQUIRED_SYSTEM_COMPUTED_FIELDS) <= names
    for m in data["system_computed_fields"]:
        if m["field"] in REQUIRED_SYSTEM_COMPUTED_FIELDS:
            assert "不允许" in m["manual_write"]


# ══════════════════════════════════════════════════════════════════════════
# 验收标准 3：字段属性完整
# ══════════════════════════════════════════════════════════════════════════

def test_ac3_every_field_has_all_attributes():
    """AC3：每个字段都具备全部登记属性且非空。"""
    for f in DICTIONARY.all_fields():
        for attr in REQUIRED_FIELD_ATTRIBUTES:
            value = getattr(f, attr, None)
            assert value is not None, f"字段 {f.name} 缺少属性 {attr}"
            if isinstance(value, str):
                assert value.strip(), f"字段 {f.name} 的属性 {attr} 为空串"


def test_ac3_attribute_checklist_covers_core_properties():
    """AC3：属性清单覆盖类型、可空、必填、默认值、写策略、来源、计算口径、校验、引用、索引。"""
    must = {
        "type", "sql_type", "nullable", "required", "default", "write_policy",
        "source", "computation", "validation", "refs", "index", "example",
        "sensitivity", "owner_module",
    }
    assert must <= set(REQUIRED_FIELD_ATTRIBUTES)


def test_ac3_required_fields_cover_requirement_scope():
    """AC3：需求原文点名的字段全部在字典里。"""
    required_names = {
        "title", "event_type", "topic_tags", "starts_at", "ends_at",
        "site_unit_id", "capacity", "require_approval", "allow_waitlist",
        "registration_deadline", "speakers", "cover_image_url", "status",
        "owner_id", "attended_count", "onsite_match_request_count",
        "post_event_opportunity_count",
    }
    names = {f.name for f in DICTIONARY.all_fields()}
    assert required_names <= names


def test_ac3_common_columns_present():
    """AC3：统一技术约定的 7 个公共列齐备。"""
    names = {f.name for f in DICTIONARY.common_columns}
    assert {"id", "org_id", "site_id", "created_at", "created_by", "updated_at",
            "deleted_at"} <= names


def test_ac3_field_types_are_allowed():
    """AC3：所有字段的逻辑类型都在白名单内。"""
    from event_dict.model import ALLOWED_TYPES
    for f in DICTIONARY.all_fields():
        assert f.type in ALLOWED_TYPES


def test_ac3_integrity_check_is_clean():
    """AC3：字典完整性自检零问题。"""
    problems = check_dictionary_integrity()
    assert problems == [], problems


def test_ac3_markdown_table_has_all_columns():
    """AC3：导出的字段表列数与字段属性数一致。"""
    md = export_field_table_markdown()
    header = md.splitlines()[0]
    assert header.count("|") == len(REQUIRED_FIELD_ATTRIBUTES) + 1


def test_ac3_csv_export_row_count():
    """AC3：CSV 导出的行数 = 字段数 + 表头。"""
    lines = [l for l in export_field_table_csv().splitlines() if l.strip()]
    assert len(lines) == len(DICTIONARY.all_fields()) + 1


# ══════════════════════════════════════════════════════════════════════════
# 边界与失败用例
# ══════════════════════════════════════════════════════════════════════════

def test_ext_valid_payload_passes():
    """EXT：合法载荷通过全部校验。"""
    validate_event_payload(base_payload(), now=NOW)


def test_ext_end_before_start_rejected():
    """EXT：结束时间早于开始时间被拒绝。"""
    with pytest.raises(ValidationError) as exc:
        validate_event_payload(
            base_payload(starts_at=(NOW + timedelta(days=7, hours=4)).isoformat(),
                         ends_at=(NOW + timedelta(days=7)).isoformat()),
            now=NOW)
    assert exc.value.field == "ends_at"


def test_ext_deadline_after_start_rejected():
    """EXT：报名截止时间晚于开始时间被拒绝。"""
    with pytest.raises(ValidationError) as exc:
        validate_event_payload(
            base_payload(registration_deadline=(NOW + timedelta(days=9)).isoformat()),
            now=NOW)
    assert exc.value.field == "registration_deadline"


def test_ext_opened_after_deadline_rejected():
    """EXT：报名开放时间晚于截止时间被拒绝。"""
    with pytest.raises(ValidationError) as exc:
        validate_event_payload(
            base_payload(registration_opened_at=(NOW + timedelta(days=6)).isoformat()),
            now=NOW)
    assert exc.value.field == "registration_opened_at"


def test_ext_capacity_bounds_rejected():
    """EXT：容量 0 与超上限被拒绝。"""
    with pytest.raises(ValidationError):
        validate_event_payload(base_payload(capacity=0), now=NOW)
    with pytest.raises(ValidationError):
        validate_event_payload(base_payload(capacity=10001), now=NOW)


def test_ext_capacity_below_existing_registrations_rejected():
    """EXT：容量小于已通过报名人数被拒绝。"""
    with pytest.raises(ValidationError) as exc:
        validate_event_payload(base_payload(capacity=10), now=NOW,
                               existing_registration_count=20)
    assert exc.value.field == "capacity"


def test_ext_too_many_topic_tags_rejected():
    """EXT：主题标签超过 10 个被拒绝。"""
    with pytest.raises(ValidationError) as exc:
        validate_event_payload(base_payload(topic_tags=[f"标签{i}" for i in range(11)]), now=NOW)
    assert exc.value.field == "topic_tags"


def test_ext_empty_topic_tags_rejected():
    """EXT：主题标签为空被拒绝。"""
    with pytest.raises(ValidationError):
        validate_event_payload(base_payload(topic_tags=[]), now=NOW)


def test_ext_too_many_speakers_rejected():
    """EXT：嘉宾超过 20 位被拒绝。"""
    many = [{"name": f"示例嘉宾{i}", "role": "guest", "org_name": "示例企业"} for i in range(21)]
    with pytest.raises(ValidationError) as exc:
        validate_event_payload(base_payload(speakers=many), now=NOW)
    assert exc.value.field == "speakers"


def test_ext_speaker_missing_required_key_rejected():
    """EXT：嘉宾缺 role 被拒绝。"""
    with pytest.raises(ValidationError):
        validate_event_payload(
            base_payload(speakers=[{"name": "示例嘉宾甲", "org_name": "示例企业"}]), now=NOW)


def test_ext_approval_without_waitlist_rejected():
    """EXT：需要审核但不允许候补被拒绝（跨字段规则）。"""
    with pytest.raises(ValidationError) as exc:
        validate_event_payload(base_payload(require_approval=True, allow_waitlist=False), now=NOW)
    assert exc.value.field == "allow_waitlist"


def test_ext_closed_meeting_requires_approval():
    """EXT：闭门会必须开启审核。"""
    with pytest.raises(ValidationError) as exc:
        validate_event_payload(base_payload(event_type="closed_meeting", require_approval=False), now=NOW)
    assert exc.value.field == "require_approval"


def test_ext_title_length_bounds():
    """EXT：活动名称长度越界被拒绝。"""
    with pytest.raises(ValidationError):
        validate_event_payload(base_payload(title="短"), now=NOW)
    with pytest.raises(ValidationError):
        validate_event_payload(base_payload(title="长" * 121), now=NOW)


def test_ext_invalid_timezone_rejected():
    """EXT：非法时区被拒绝。"""
    with pytest.raises(ValidationError) as exc:
        validate_event_payload(base_payload(timezone="Asia/Shanghai/../etc"), now=NOW)
    assert exc.value.field == "timezone"


def test_ext_terminal_state_cannot_transition():
    """EXT：终态（已结束 / 已取消）不可再流转。"""
    for terminal in ("finished", "cancelled"):
        with pytest.raises(ValidationError):
            assert_transition_allowed(terminal, "ongoing")


def test_ext_illegal_transition_rejected():
    """EXT：草稿直接跳到进行中被拒绝。"""
    with pytest.raises(ValidationError):
        assert_transition_allowed("draft", "ongoing")


def test_ext_clock_drives_registration_open_to_upcoming():
    """EXT：到达报名截止时间后状态自动推进。"""
    deadline = NOW + timedelta(hours=1)
    assert next_status_by_clock(
        "registration_open", now=NOW + timedelta(hours=2),
        registration_deadline=deadline,
        starts_at=NOW + timedelta(days=5), ends_at=NOW + timedelta(days=5, hours=4),
    ) == "upcoming"


def test_ext_clock_drives_upcoming_to_ongoing():
    """EXT：到达开始时间后状态自动推进。"""
    assert next_status_by_clock(
        "upcoming", now=NOW + timedelta(days=6),
        registration_deadline=None,
        starts_at=NOW + timedelta(days=5), ends_at=NOW + timedelta(days=5, hours=4),
    ) == "ongoing"


def test_ext_clock_drives_ongoing_to_finished():
    """EXT：到达结束时间后状态自动推进。"""
    assert next_status_by_clock(
        "ongoing", now=NOW + timedelta(days=5, hours=5),
        registration_deadline=None,
        starts_at=NOW + timedelta(days=5), ends_at=NOW + timedelta(days=5, hours=4),
    ) == "finished"


def test_ext_clock_does_not_move_terminal_state():
    """EXT：终态不被时钟推进。"""
    for terminal in ("finished", "cancelled", "draft"):
        assert next_status_by_clock(
            terminal, now=NOW + timedelta(days=30),
            registration_deadline=NOW, starts_at=NOW, ends_at=NOW,
        ) == terminal


def test_ext_stub_data_is_fictional():
    """EXT：桩数据不含真实企业名或个人信息（只含「示例」字样）。"""
    reg = build_registry()
    for sp in reg.speaker.list_by_names(["示例讲师甲"]):
        assert "示例" in sp.name
        assert "示例" in sp.org_name


def test_ext_ddl_contains_enum_checks():
    """EXT：DDL 里带状态与类型的枚举 CHECK 约束。"""
    ddl = render_full_ddl()
    assert "ck_event_status_enum" in ddl
    assert "ck_event_type_enum" in ddl
    assert "registration_open" in ddl
    assert "roadshow" in ddl


def test_ext_summary_numbers_are_consistent():
    """EXT：汇总数字与字典实际内容一致。"""
    s = export_summary()
    assert s["event_status_count"] == 6
    assert s["event_type_count"] == 5
    assert s["field_total"] == len(DICTIONARY.all_fields())
    assert set(REQUIRED_SYSTEM_COMPUTED_FIELDS) <= set(s["system_computed_fields"])


# ---------------------------------------------------------------------------
# 复跑可用性回归（买方在 Windows 默认代码页 / 仓库内虚拟环境下也能一键复跑）
# ---------------------------------------------------------------------------


def test_ext_requirements_file_is_pure_ascii():
    """EXT：requirements.txt 必须是纯 ASCII。

    中文 Windows 的默认代码页是 GBK，pip 读取 requirements.txt 时按 locale 解码，
    文件里只要有一个非 ASCII 字节就会 UnicodeDecodeError（exit 2）——买方一键复跑
    第一步就挂。这里直接断言字节层面全 ASCII，防止注释被改回中文。
    """
    from pathlib import Path

    raw = (Path(__file__).resolve().parents[1] / "requirements.txt").read_bytes()
    offenders = [i for i, b in enumerate(raw) if b > 0x7F]
    assert raw, "requirements.txt 不能为空"
    assert not offenders, "requirements.txt 必须纯 ASCII，非 ASCII 字节偏移：%r" % offenders[:8]
    text = raw.decode("ascii")
    assert "pytest" in text, "requirements.txt 必须声明 pytest"


def test_ext_forbidden_scan_ignores_dependency_trees_and_catches_markers(tmp_path, monkeypatch):
    """EXT：禁词扫描只扫交付源码，且真的会命中（不是永远绿）。

    两件事一起验：
    1) 无 .git 时（买方解包匿名 tarball）回退到白名单目录，第三方依赖目录不被扫，
       因此把虚拟环境建在仓库里不会扫进 site-packages 造成假失败；
    2) 白名单目录里塞一个含模板标记词的文件，扫描必须命中——证明扫描没有被改成永远 PASS。
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "run_all_under_test", str(__import__("pathlib").Path(__file__).resolve().parents[1] / "scripts" / "run_all.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # 标记词按字符拼接，避免本文件自身命中第 8/8 步的禁词扫描
    mark_a = "TO" + "DO"
    mark_b = "place" + "holder"
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "planted.md").write_text("# 负向自测\n" + mark_a + ": 必须被扫出来\n",
                                                   encoding="utf-8")
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor" / "x.py").write_text(mark_a + " " + mark_b + "\n", encoding="utf-8")
    monkeypatch.setattr(mod, "ROOT", tmp_path)

    hits, scanned, mode = mod.scan_forbidden()
    assert "白名单" in mode, "无 .git 时应回退到白名单模式，实际：%s" % mode
    assert scanned == 1, "只应扫到白名单目录里的 1 个文本文件，实际 %d" % scanned
    assert any("planted.md" in h for h in hits), "受控文件里的标记词必须被命中，实际命中：%r" % hits
    assert not any("vendor" in h for h in hits), "白名单外的依赖目录不能被扫"


# ── EXT：跨平台字节可复现（行尾 LF）与数据库脚本的输入校验/异常清理 ──────────


def _load_script(name: str):
    """按路径加载 scripts/ 下的脚本模块（它们不是包内模块）。"""
    import importlib.util
    from pathlib import Path

    script = Path(__file__).resolve().parents[1] / "scripts" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name + "_under_test", str(script))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_ext_gitattributes_pins_lf_and_binary():
    """EXT：仓库必须用 .gitattributes 固定行尾为 LF，并把 PNG 声明为 binary。

    没有这条声明时，Windows 的 core.autocrlf=true 会让入库/取出的文本变成 CRLF，
    同一份字典在 Linux 上重生成就与仓库字节不同——「逐字节可复现」不成立。
    """
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / ".gitattributes").read_text(encoding="utf-8")
    assert "* text=auto eol=lf" in text, ".gitattributes 必须全局固定 LF"
    for suffix in ("py", "md", "json", "csv", "sql", "txt", "log"):
        assert "*.%s" % suffix in text, ".gitattributes 缺少 *.%s 的 text eol=lf 声明" % suffix
    assert "*.png" in text and "binary" in text, "PNG 必须声明为 binary，禁止行尾转换"


def test_ext_gen_all_writes_lf_bytes(tmp_path, monkeypatch):
    """EXT：gen_all 写盘必须是 LF 字节（Windows 上也不能被换成 CRLF）。"""
    gen = _load_script("gen_all")
    monkeypatch.setattr(gen, "ROOT", tmp_path)
    assert gen.write_outputs() == 0

    outputs = gen.build_outputs()
    assert len(outputs) == 13, "导出物数量应为 13，实际 %d" % len(outputs)
    for rel in outputs:
        data = (tmp_path / rel).read_bytes()
        assert b"\r\n" not in data, "%s 写盘后含 CRLF，跨平台不可复现" % rel
        assert data == outputs[rel].encode("utf-8"), "%s 的磁盘字节与生成内容不一致" % rel


def test_ext_gen_all_check_rejects_crlf_export(tmp_path, monkeypatch):
    """EXT：把导出物换成 CRLF 版本后，--check 必须非 0（旧实现用 read_text 会假绿）。"""
    gen = _load_script("gen_all")
    monkeypatch.setattr(gen, "ROOT", tmp_path)
    assert gen.write_outputs() == 0
    assert gen.check_outputs() == 0, "刚生成的导出物应当通过校验"

    victim = tmp_path / "export" / "event-object-dictionary.json"
    crlf = victim.read_bytes().replace(b"\n", b"\r\n")
    victim.write_bytes(crlf)
    assert gen.check_outputs() != 0, "CRLF 版本必须被判为不一致（否则就是假绿）"


def test_ext_gen_all_check_rejects_missing_export(tmp_path, monkeypatch):
    """EXT：删掉任意一个导出物后，--check 必须非 0（缺失不能被静默忽略）。"""
    gen = _load_script("gen_all")
    monkeypatch.setattr(gen, "ROOT", tmp_path)
    assert gen.write_outputs() == 0

    (tmp_path / "docs" / "db-constraints.md").unlink()
    assert gen.check_outputs() != 0, "导出物缺失时 --check 必须失败"


def test_ext_pg16_url_validation_rejects_and_redacts():
    """EXT：PG16_URL 形态校验必须拒绝非法 scheme，且任何输出都不回显口令。"""
    pg = _load_script("pg16_verify")
    secret = "".join(["S3cr3t", "Passw0rd"])   # 拼接构造，避免仓库自检把它当成真实口令

    ok, why = pg._validate_url("mysql://user:" + secret + "@db.internal:3306/app")
    assert ok is False, "非 postgresql/postgres 的 scheme 必须被拒绝"
    assert "postgresql" in why, "错误说明应指出期望的 scheme"
    assert secret not in why, "错误说明不得回显口令"

    assert pg._validate_url("postgresql://db.internal:5432")[0] is False, "缺数据库名应被拒绝"
    assert pg._validate_url("postgresql:///appdb")[0] is False, "缺主机名应被拒绝"
    assert pg._validate_url("not-a-url")[0] is False, "没有 scheme 的串应被拒绝"

    good = "postgresql://bob:" + secret + "@db.internal:5432/appdb?sslmode=require"
    assert pg._validate_url(good)[0] is True
    redacted = pg._redact_url(good)
    assert secret not in redacted and "***" in redacted, "脱敏后的连接串不得含口令"


def test_ext_pg16_cleanup_survives_unknown_roles():
    """EXT：异常路径的清理在角色名仍为 None 时也不能抛错（否则会掩盖原始失败）。"""
    pg = _load_script("pg16_verify")

    class FakeCur:
        def __init__(self):
            self.executed = []

        def execute(self, sql, params=None):
            self.executed.append(sql)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    cur = FakeCur()
    pg._drop_roles(cur, None, None, None)          # 不应抛错
    assert cur.executed == [], "三个名字都是 None 时不应执行任何 DROP/REVOKE"
    pg._cleanup(None)                              # 连接都没建起来时也不应抛错
    assert "160000" in (pg.__doc__ or ""), "脚本必须硬断言 server_version_num >= 160000"


def test_ext_fault_cleanup_script_present():
    """EXT：异常路径清理的负向验证脚本必须存在，并真的查残留。"""
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "scripts" / "pg16_fault_cleanup.py").read_text(
        encoding="utf-8")
    assert "event_neg_runner_" in src, "需要一个只建角色、不能建表的临时身份"
    assert "CREATEROLE" in src
    assert "pg_roles where rolname like any" in src.lower(), "必须真的查 pg_roles 统计残留"


# ── EXT：数据库脚本必须只动「自己创建的对象」（不删别人的表/角色） ────────────


def _pg16_src() -> str:
    from pathlib import Path

    return (Path(__file__).resolve().parents[1] / "scripts" / "pg16_verify.py").read_text(
        encoding="utf-8")


def test_ext_pg16_table_name_is_random_not_fixed():
    """EXT：验证用表名必须带随机后缀，不能是固定名（固定名会撞上别人的表）。"""
    src = _pg16_src()
    assert "TABLE_PREFIX" in src, "表名必须以固定前缀 + 随机后缀的方式生成"
    assert "def _pick_table" in src, "需要一个先探测再取名的函数"
    assert "to_regclass" in src, "取名前必须用 to_regclass 探测同名表"
    assert "token_hex(4)" in src, "随机后缀应由 secrets.token_hex(4) 产生"
    assert "DROP TABLE IF EXISTS \" + TABLE" not in src, "不得再对固定表名发无条件 DROP"


def test_ext_pg16_cleanup_only_drops_self_created():
    """EXT：只有本次创建的表才允许 DROP；未创建时清理必须不发 DDL。"""
    pg = _load_script("pg16_verify")

    class FakeCur:
        def __init__(self):
            self.executed = []

        def execute(self, sql, params=None):
            self.executed.append(sql)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    cur = FakeCur()
    conn = type("C", (), {"cursor": lambda self: cur, "close": lambda self: None})()

    # 三种「没建过表」的情形：都必须零 DDL
    pg._cleanup(conn, table=None, table_created=False)
    pg._cleanup(conn, table="event_dict_verify_event_deadbeef", table_created=False)
    pg._cleanup(None, table="event_dict_verify_event_deadbeef", table_created=False)
    assert all("DROP" not in sql.upper() for sql in cur.executed), \
        "未创建的表不得出现在 DROP 里：%r" % (cur.executed,)

    # 只有 created=True 且名字存在时才发 DROP
    pg._cleanup(conn, table="event_dict_verify_event_deadbeef", table_created=True)
    drops = [sql for sql in cur.executed if "DROP TABLE" in sql.upper()]
    assert len(drops) == 1 and "event_dict_verify_event_deadbeef" in drops[0], \
        "本次自建的表必须被清理：%r" % (cur.executed,)


def test_ext_pg16_role_collision_never_drops_existing_role():
    """EXT：临时角色撞名时只能换后缀重试，不能 DROP 既有角色。"""
    pg = _load_script("pg16_verify")
    src = _pg16_src()

    assert "def _pick_roles" in src
    pick = src[src.index("def _pick_roles"):]
    pick = pick[:pick.index("\ndef ", 1)] if "\ndef " in pick[1:] else pick
    assert "DROP ROLE" not in pick.upper(), "取名阶段绝不能 DROP 任何既有角色"
    assert "range(3)" in pick, "撞名最多重试三次"
    assert "raise RuntimeError" in pick, "三次都撞必须报错退出，而不是删掉别人的角色"
    assert "160000" in (pg.__doc__ or "")


def test_ext_pg16_abort_path_has_no_ddl():
    """EXT：URL 校验/版本闸门失败的中止路径必须是零 DDL（不建也不删）。"""
    src = _pg16_src()
    head = src[:src.index("def main(")]

    # 版本闸门必须出现在取名/建表之前，否则中止路径会留下对象
    assert "server_version_num" in src
    assert src.index("server_version_num") < src.index("_pick_table("), \
        "版本闸门必须早于取名与建表，否则中止路径会留下对象"
    assert "_pick_table(" in src and "table_created = True" in src, \
        "建表动作必须由 created 标记保护"
    # main 在取名（_pick_table）之前的一段只能是校验：不得出现任何破坏性语句
    pre = src[src.index("def main("):src.index("_pick_table(")]
    for word in ("DROP ", "CREATE ", "ALTER ", "GRANT ", "REVOKE ", "TRUNCATE "):
        assert word not in pre, "校验阶段不得出现破坏性语句：%s" % word


def test_ext_safety_cases_script_covers_existing_table():
    """EXT：仓库自带的负向用例必须真的预置同名表、插入可辨认的行并断言其存活。"""
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "scripts" / "pg16_safety_cases.py").read_text(
        encoding="utf-8")
    assert "BUYER-PRODUCTION-ROW-A" in src and "BUYER-PRODUCTION-ROW-B" in src
    assert "LEGACY_TABLE" in src, "旧固定表名的场景也要覆盖（正常跑不得碰既有表）"
    assert "已存在同名表" in src
    for word in ("CREATE", "DROP", "ALTER", "GRANT", "REVOKE", "TRUNCATE"):
        assert word in src, "中止路径的 SQL 序列必须逐个检查破坏性关键字：%s" % word
    assert "return 2" in src, "缺 PG16_URL 时必须显式 SKIP（退出码 2），不能静默 PASS"


# ── EXT：任何 DROP 都必须在 created 守卫下（第八轮） ────────────────────────


def _drop_execute_calls(text: str):
    """列出所有 execute(...) 里 SQL 以 DROP TABLE / DROP ROLE 开头的调用及其所在函数。"""
    import ast

    tree = ast.parse(text)
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        seg = ast.get_source_segment(text, node) or ""
        for sub in ast.walk(node):
            if not isinstance(sub, ast.Call) or not sub.args:
                continue
            fname = getattr(sub.func, "attr", "") or getattr(sub.func, "id", "")
            if fname != "execute":
                continue
            arg = ast.get_source_segment(text, sub.args[0]) or ""
            sql = arg.strip().strip('"\'')
            if sql.upper().startswith(("DROP TABLE", "DROP ROLE")):
                found.append((node.name, seg, sql))
    return found


def test_ext_every_drop_execute_is_created_guarded():
    """EXT：scripts/*.py 里每条 DROP TABLE/DROP ROLE 所在的函数都必须有 created 守卫。

    第六、七轮的两次事故都是「对不属于自己的对象发无条件 DROP」。这条静态断言把
    「DELETE 别人的数据」挡在代码评审之前：只要 execute 的 SQL 以 DROP 开头，所在函数
    就必须出现 created 标记（created / table_created / runner_created / legacy_created…）。
    """
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    offenders = []
    total = 0
    for path in sorted((root / "scripts").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for func_name, func_src, sql in _drop_execute_calls(text):
            total += 1
            if "created" not in func_src.lower():
                offenders.append("%s:%s -> %s" % (path.name, func_name, sql[:60]))
    assert total >= 5, "应扫描到至少 5 条 DROP 调用，实际 %d（扫描器可能失效）" % total
    assert not offenders, "以下 DROP 没有 created 守卫：%r" % (offenders,)


def test_ext_no_unconditional_drop_on_fixed_names():
    """EXT：安全负向脚本不得再对固定表名发无条件 DROP（第七轮事故的原始形态）。"""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    safety = (root / "scripts" / "pg16_safety_cases.py").read_text(encoding="utf-8")
    assert "EXISTING_TABLE" not in safety, "固定夹具名常量必须删掉，改为随机后缀 + 预检"
    assert "feedface" not in safety, "不得再固定 secrets.token_hex 的返回值"
    # 固定名可以出现在清理里，但只能在 created 守卫下（由上一条 AST 断言整体约束）
    assert safety.count("DROP TABLE IF EXISTS ") >= 2, "清理仍应对自建表发 DROP"
    assert "if created:" in safety, "每个 DROP 都必须先判 created"
    assert "to_regclass" in safety, "取名必须用 to_regclass 预检占用情况"
    assert "既有对象快照比对" in safety and "自建夹具" in safety, \
        "两条分支都要在日志里打印是快照比对还是自建夹具"
    assert "_tmp_forced_suffix" not in safety, "wrapper 必须写到系统临时目录，不能落进受版本控制的 scripts/"
    assert "TemporaryDirectory" in safety, "wrapper 应使用临时目录，异常中断也不污染仓库"


def test_ext_independent_preexisting_guard_script():
    """EXT：必须有一个独立脚本预置两张表，跑完验证脚本后逐行比对（排除自证）。"""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    guard = root / "scripts" / "pg16_preexisting_guard.py"
    assert guard.is_file(), "缺少独立预置对象保护脚本"
    src = guard.read_text(encoding="utf-8")
    for token in ("to_regclass", "created", "pg16_verify.py", "INDEP-LEGACY-ROW-A",
                  "INDEP-RANDOM-ROW-A", "一字不差", "return 2"):
        assert token in src, "独立保护脚本缺少关键逻辑：%s" % token
    assert "DROP TABLE" not in src.split("def main(")[0] or "created" in src.split("def main(")[0].lower()


def test_ext_guard_script_is_wired_into_run_all():
    """EXT：独立保护脚本必须接进 8 步链的第 4/8 步，否则一键复跑并不覆盖它。"""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    run_all = (root / "scripts" / "run_all.py").read_text(encoding="utf-8")
    assert "scripts/pg16_preexisting_guard.py" in run_all, "第 4/8 步必须包含独立保护脚本"
    assert "pg16-preexisting-guard.log" in run_all, "独立保护脚本的真实输出必须落 docs/checks/"


def test_ext_fault_runner_collision_never_drops_role():
    """EXT：fault 脚本的随机 runner 撞名时只能换后缀，不能 DROP 既有角色。"""
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "scripts" / "pg16_fault_cleanup.py").read_text(
        encoding="utf-8")
    assert "def _pick_runner" in src, "runner 名必须走「探测 + 重试」，而不是撞名就删"
    pick = src[src.index("def _pick_runner"):]
    pick = pick[:pick.index("\n\ndef ", 1)] if "\n\ndef " in pick[1:] else pick
    assert "DROP ROLE" not in pick.upper(), "取名阶段绝不能 DROP 既有角色"
    assert "range(3)" in pick and "raise RuntimeError" in pick, "三次撞名必须报错退出"

