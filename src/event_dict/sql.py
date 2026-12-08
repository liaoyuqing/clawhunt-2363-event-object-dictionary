"""由字段字典生成 PostgreSQL DDL（含系统计算字段只读触发器）。

这是「字典 → 迁移」的一条可复跑链路：DDL 不是手抄的，
而是 scripts/gen_all.py 从 DICTIONARY 生成，保证字典与库结构同源。

真接入时用 Alembic 写同样的 DDL（见 README 的「与 Alembic 的对接点」）。

安全模型（本单的强制点核心）：
- 系统计算列由「角色」而不是「会话开关」保护。
- 只有数据库角色 event_compute_writer 的成员可以写计算列；
  应用连接角色（event_app_role 及其登录角色）无论执行 SET 任何会话参数，
  都不具备 event_compute_writer 成员资格，因此改不动计算列。
- 触发器用 pg_has_role(current_user, event_compute_writer, USAGE) 判定，
  这是数据库引擎级的角色隶属检查，不是可被应用会话自行开启的自定义开关。
"""

from __future__ import annotations

from typing import List, Optional

from .dictionary import DICTIONARY

# 换行符（避免源码里出现反斜杠转义，便于跨平台维护）
NL = chr(10)

# 计算列：应用角色不得写
COMPUTED_COLUMNS = (
    "attended_count",
    "onsite_match_request_count",
    "post_event_opportunity_count",
)

# 默认角色名（生产口径）；验证脚本会传入带后缀的临时角色名以免污染共享库
DEFAULT_COMPUTE_WRITER_ROLE = "event_compute_writer"
DEFAULT_APP_ROLE = "event_app_role"


def _role_name(value: Optional[str], default: str) -> str:
    return value if value else default


def _column_ddl() -> List[str]:
    """生成列定义（不带尾逗号，由调用方统一追加逗号并拼接约束）。"""
    out: List[str] = []
    for f in DICTIONARY.all_fields():
        parts = ['    "%s"' % f.name, f.sql_type]
        if not f.nullable:
            parts.append("NOT NULL")
        if f.name == "id":
            parts.append("PRIMARY KEY")
        out.append(" ".join(parts))
    return out


def render_roles_ddl(compute_role: Optional[str] = None, app_role: Optional[str] = None) -> str:
    """生成角色与授权的 DDL（幂等，可重复执行）。

    - event_compute_writer：系统计算任务专用，NOLOGIN；
    - event_app_role：应用连接专用，NOLOGIN；
    - 把 event_app_role 授予真实应用登录角色的语句作为注释给出，部署时由 DBA 执行。
    """
    cw = _role_name(compute_role, DEFAULT_COMPUTE_WRITER_ROLE)
    app = _role_name(app_role, DEFAULT_APP_ROLE)
    return NL.join([
        "-- ── 角色与最小授权（幂等）──────────────────────────────────────",
        "-- 系统计算任务专用角色：不可登录，只能由计算任务以 SET ROLE 或成员身份使用。",
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '%s')" % cw,
        "THEN CREATE ROLE %s NOLOGIN; END IF; END $$;" % cw,
        "-- 应用连接专用角色：不可登录，由真实应用登录角色继承。",
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '%s')" % app,
        "THEN CREATE ROLE %s NOLOGIN; END IF; END $$;" % app,
        "-- 部署时由 DBA 执行（示例，把 <应用登录角色> 换成真实登录角色）：",
        "--   GRANT %s TO <应用登录角色>;" % app,
        "--   -- 应用登录角色只授予 %s，绝不授予 %s" % (app, cw),
        "-- 计算任务连接后以 SET ROLE %s 运行；应用连接以 SET ROLE %s 运行。" % (cw, app),
        "",
    ])


def render_grants_ddl(table: str = "event", compute_role: Optional[str] = None,
                      app_role: Optional[str] = None) -> str:
    """生成表级授权：应用角色只能读写业务列，计算列只读。

    触发器负责「写入计算列即报错」，列级授权再加一层最小权限：
    event_app_role 对计算列只有 SELECT，没有 UPDATE。
    """
    cw = _role_name(compute_role, DEFAULT_COMPUTE_WRITER_ROLE)
    app = _role_name(app_role, DEFAULT_APP_ROLE)
    non_computed = [f.name for f in DICTIONARY.all_fields() if f.name not in COMPUTED_COLUMNS]
    col_list = ", ".join('"%s"' % c for c in non_computed)
    computed_list = ", ".join('"%s"' % c for c in COMPUTED_COLUMNS)
    return NL.join([
        "-- ── 表级授权（最小权限）──────────────────────────────────────────",
        "-- PG 15+ 起 public schema 默认不向 PUBLIC 授予 USAGE/CREATE，需显式授予。",
        "-- 部署时把 public 换成实际 schema。",
        "GRANT USAGE ON SCHEMA public TO {app};".format(app=app),
        "GRANT USAGE ON SCHEMA public TO {cw};".format(cw=cw),
        "-- 应用角色：业务列可读写；计算列只读（无 UPDATE 权限）。",
        "GRANT SELECT, INSERT ON {t} TO {app};".format(t=table, app=app),
        "GRANT UPDATE ({cols}) ON {t} TO {app};".format(cols=col_list, t=table, app=app),
        "GRANT SELECT ({cc}) ON {t} TO {app};".format(cc=computed_list, t=table, app=app),
        "-- 计算任务角色：可 UPDATE 全部列（含计算列）。",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON {t} TO {cw};".format(t=table, cw=cw),
        "",
    ])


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
    body_with_commas = [line + "," for line in body]
    return NL.join(head + body_with_commas + tail) + NL


def render_indexes(table: str = "event") -> str:
    return NL.join([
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


def render_computed_readonly_trigger(table: str = "event",
                                     compute_role: Optional[str] = None) -> str:
    """生成「系统计算列仅 event_compute_writer 成员可写」的触发器。

    判定用 pg_has_role(current_user, event_compute_writer, USAGE)：
    - current_user 是「当前有效角色」，SET ROLE 之后会变化，所以应用角色即使
      SET ROLE 也拿不到计算权；
    - USAGE 表示「是成员或可 SET ROLE 到该角色」，是数据库引擎的角色隶属检查，
      不存在任何会话参数能让非成员绕过。
    """
    cw = _role_name(compute_role, DEFAULT_COMPUTE_WRITER_ROLE)
    cols = " OR ".join('NEW."%s" IS DISTINCT FROM OLD."%s"' % (c, c) for c in COMPUTED_COLUMNS)
    return NL.join([
        "-- 系统计算字段只读触发器：非 %s 成员修改 %s 时直接报错。" % (cw, ", ".join(COMPUTED_COLUMNS)),
        "-- 判定基于角色隶属（pg_has_role），不是会话级开关，应用角色无法自行开启。",
        "CREATE OR REPLACE FUNCTION %s_reject_computed_write() RETURNS trigger AS $$" % table,
        "BEGIN",
        "    IF pg_has_role(current_user, '%s', 'USAGE') THEN" % cw,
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


def render_security_section(compute_role: Optional[str] = None,
                            app_role: Optional[str] = None) -> str:
    """生成安全控制说明 + 部署步骤（供 docs 与正文引用）。"""
    cw = _role_name(compute_role, DEFAULT_COMPUTE_WRITER_ROLE)
    app = _role_name(app_role, DEFAULT_APP_ROLE)
    return NL.join([
        "-- ── 安全控制（角色强制，非会话开关）────────────────────────────",
        "-- 1) %s / %s 均为 NOLOGIN，无法直接登录；" % (cw, app),
        "-- 2) 真实登录角色只被 GRANT %s，绝不被 GRANT %s；" % (app, cw),
        "-- 3) 触发器以 pg_has_role(current_user, '%s', 'USAGE') 判定，" % cw,
        "--    应用角色即使 SET 任何 GUC / 会话参数也拿不到成员资格；",
        "-- 4) 列级授权再加一层：应用角色对计算列无 UPDATE 权限。",
        "",
    ])


def render_full_ddl(table: str = "event", compute_role: Optional[str] = None,
                    app_role: Optional[str] = None) -> str:
    return (
        render_roles_ddl(compute_role, app_role)
        + NL
        + render_create_table(table)
        + NL
        + render_indexes(table)
        + NL
        + render_computed_readonly_trigger(table, compute_role)
        + NL
        + render_grants_ddl(table, compute_role, app_role)
        + NL
        + render_security_section(compute_role, app_role)
    )


if __name__ == "__main__":  # pragma: no cover
    print(render_full_ddl())
