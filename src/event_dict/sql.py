"""由字段字典生成 PostgreSQL DDL（含系统计算字段只读触发器）。

这是「字典 → 迁移」的一条可复跑链路：DDL 不是手抄的，
而是 scripts/gen_all.py 从 DICTIONARY 生成，保证字典与库结构同源。

真接入时用 Alembic 写同样的 DDL（见 README 的「与 Alembic 的对接点」）。
"""

from __future__ import annotations

from typing import List

from .dictionary import DICTIONARY
from .model import SYSTEM_COMPUTED

# 计算列：应用角色不得写
COMPUTED_COLUMNS = (
    "attended_count",
    "onsite_match_request_count",
    "post_event_opportunity_count",
)

# 系统计算任务写入计算列时使用的会话级开关（见触发器实现）
COMPUTE_SESSION_FLAG = "event.allow_computed_write"


def _column_ddl() -> List[str]:
    """生成列定义（不带尾逗号，由调用方拼接约束后统一收尾）。"""
    lines: List[str] = []
    for f in DICTIONARY.all_fields():
        parts = ['    "%s"' % f.name, f.sql_type]
        if not f.nullable:
            parts.append("NOT NULL")
        if f.name == "id":
            parts.append("PRIMARY KEY")
        lines.append(" ".join(parts))
    return lines


def render_create_table(table: str = "event") -> str:
    """生成 CREATE TABLE 语句。"""
    head = [
        "-- 由 scripts/gen_all.py 从字段字典自动生成，请勿手工编辑。",
        "-- 对象：%s（%s）" % (DICTIONARY.object_label, DICTIONARY.object_code),
        "-- 阶段：%s / %s" % (DICTIONARY.stage, DICTIONARY.module),
        "CREATE TABLE IF NOT EXISTS " + table + " (",
    ]
    body = _column_ddl()
    counts_check = (
        "    CONSTRAINT ck_{t}_counts CHECK ("
        "registration_count >= 0 AND registration_count <= capacity"
        " AND attended_count >= 0 AND attended_count <= capacity"
        " AND onsite_match_request_count >= 0 AND post_event_opportunity_count >= 0"
        " AND waitlist_count >= 0)"
    ).format(t=table)
    tail = [
        "    CONSTRAINT ck_{t}_status_enum CHECK (status IN "
        "('draft','registration_open','upcoming','ongoing','finished','cancelled')),".format(t=table),
        "    CONSTRAINT ck_{t}_type_enum CHECK (event_type IN "
        "('public_event','member_exclusive','closed_meeting','bootcamp','roadshow')),".format(t=table),
        "    CONSTRAINT ck_{t}_capacity_positive CHECK (capacity >= 1 AND capacity <= 10000),".format(t=table),
        "    CONSTRAINT ck_{t}_time_order CHECK (ends_at > starts_at),".format(t=table),
        counts_check + ",",
        "    CONSTRAINT ck_{t}_approval_waitlist CHECK (NOT require_approval OR allow_waitlist)".format(t=table),
        ");",
    ]
    # 列定义与约束之间补逗号：最后一行不带逗号
    body_with_commas = [line + "," for line in body[:-1]] + body[-1:]
    return "\n".join(head + body_with_commas + tail) + "\n"


def render_indexes(table: str = "event") -> str:
    return "\n".join([
        "-- 索引（由 scripts/gen_all.py 生成）",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_%s_org_title_active ON %s (org_id, title) WHERE deleted_at IS NULL;"
        % (table, table),
        "CREATE INDEX IF NOT EXISTS idx_%s_org_status_start ON %s (org_id, status, starts_at);"
        % (table, table),
        "CREATE INDEX IF NOT EXISTS idx_%s_org_type_start ON %s (org_id, event_type, starts_at);"
        % (table, table),
        "CREATE INDEX IF NOT EXISTS idx_%s_site_unit_time ON %s (site_unit_id, starts_at, ends_at);"
        % (table, table),
        "CREATE INDEX IF NOT EXISTS idx_%s_topic_tags_gin ON %s USING GIN (topic_tags);" % (table, table),
        "CREATE INDEX IF NOT EXISTS idx_%s_owner ON %s (owner_id);" % (table, table),
        "",
    ])


def render_computed_readonly_trigger(table: str = "event") -> str:
    """生成「系统计算列禁止应用角色写入」的触发器（验收标准 2 的数据库层强制点）。

    系统计算任务写计算列前先 SET LOCAL event.allow_computed_write = 'on'；
    应用角色的会话没有这个设置，因此改不动计算列。
    """
    cols = " OR ".join('NEW."%s" IS DISTINCT FROM OLD."%s"' % (c, c) for c in COMPUTED_COLUMNS)
    return "\n".join([
        "-- 系统计算字段只读触发器：应用角色尝试修改 %s 时直接报错。" % ", ".join(COMPUTED_COLUMNS),
        "-- 系统计算任务写入时先执行 SET LOCAL %s = 'on'，" % COMPUTE_SESSION_FLAG,
        "-- 应用角色的会话没有这个设置，因此改不动计算列。",
        "CREATE OR REPLACE FUNCTION %s_reject_computed_write() RETURNS trigger AS $$" % table,
        "DECLARE",
        "    allow boolean := false;",
        "BEGIN",
        "    BEGIN",
        "        allow := current_setting('%s', true) = 'on';" % COMPUTE_SESSION_FLAG,
        "    EXCEPTION WHEN OTHERS THEN",
        "        allow := false;",
        "    END;",
        "    IF allow THEN",
        "        RETURN NEW;",
        "    END IF;",
        "    IF %s THEN" % cols,
        "        RAISE EXCEPTION 'system_computed field is read-only: %s'"
        % ", ".join(COMPUTED_COLUMNS),
        "            USING ERRCODE = 'check_violation';",
        "    END IF;",
        "    RETURN NEW;",
        "END;",
        "$$ LANGUAGE plpgsql;",
        "",
        "DROP TRIGGER IF EXISTS trg_%s_reject_computed_write ON %s;" % (table, table),
        "CREATE TRIGGER trg_%s_reject_computed_write" % table,
        "    BEFORE UPDATE ON %s" % table,
        "    FOR EACH ROW",
        "    EXECUTE FUNCTION %s_reject_computed_write();" % table,
        "",
    ])


def render_full_ddl(table: str = "event") -> str:
    return (
        render_create_table(table)
        + "\n"
        + render_indexes(table)
        + "\n"
        + render_computed_readonly_trigger(table)
    )


if __name__ == "__main__":  # pragma: no cover
    print(render_full_ddl())
