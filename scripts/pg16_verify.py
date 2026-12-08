#!/usr/bin/env python3
"""在 PostgreSQL 16 上实测「系统计算字段不可手填」的数据库层强制点。

用法：
    PG16_URL=postgresql://<user>:<password>@<host>:<port>/<db> python scripts/pg16_verify.py

连接串只从环境变量读，**不写进仓库**。缺环境变量时脚本跳过并退出码 0，
并在输出里说明「未执行数据库层验证」，便于在无库环境里跑全套一键复跑。

安全模型（本脚本的核心验证目标）：
  系统计算列由「数据库角色」强制保护，而不是会话级开关。
  只有 event_compute_writer 角色成员可写计算列；应用角色即使自行
  SET 任何会话参数（包括旧版曾用的 event.allow_computed_write）也无法绕过。

实测内容：
  1. 建两个临时角色（带 _v2363 后缀，跑完 DROP，不污染共享库）：
     event_compute_writer_v2363（计算任务）、event_app_role_v2363（应用）；
  2. 用字典生成的 DDL 建表（含角色、触发器、表级最小授权）；
  3. 插入一条活动；
  4. [负向-列权限层] 应用角色 UPDATE 计算列 → 被拒绝（无列级 UPDATE 权限）；
  5. [负向-触发器层] 先给应用角色临时授予计算列 UPDATE（模拟最坏误配），
     应用角色再 SET event.allow_computed_write = 'on'（旧开关已不存在/无效），
     然后 UPDATE 计算列 → 仍被触发器拒绝，证明会话开关无法绕过角色强制；
  6. [正向] SET ROLE event_compute_writer_v2363 后写计算列 → 成功；
  7. 应用角色 UPDATE 业务字段（title）→ 成功（触发器只拦计算列，不误伤业务字段）；
  8. 应用角色/计算角色写非法状态、非法类型 → 被 CHECK 约束拒绝；
  9. 清理：DROP TABLE + DROP 两个临时角色（幂等，先删表再删角色）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from event_dict.sql import render_full_ddl  # noqa: E402

TABLE = "event_dict_verify_event"

# 带后缀的临时角色名：避免污染共享库、可安全 DROP
COMPUTE_ROLE = "event_compute_writer_v2363"
APP_ROLE = "event_app_role_v2363"

COMPUTED_COLUMNS = (
    "attended_count",
    "onsite_match_request_count",
    "post_event_opportunity_count",
)

COMPUTED_COL_LIST = ", ".join(COMPUTED_COLUMNS)


def log(msg: str) -> None:
    print(msg, flush=True)


INSERT_SQL = (
    "INSERT INTO " + TABLE + " ("
    "id, org_id, site_id, created_at, created_by, updated_at, deleted_at, "
    "title, event_type, topic_tags, starts_at, ends_at, timezone, "
    "site_unit_id, capacity, require_approval, allow_waitlist, "
    "registration_deadline, registration_opened_at, speakers, "
    "cover_image_url, status, status_changed_at, owner_id, "
    "attended_count, onsite_match_request_count, post_event_opportunity_count, "
    "registration_count, waitlist_count, subtitle, venue_note, "
    "attendee_remark, publish_at, cover_image_alt"
    ") VALUES ("
    "gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), "
    "now(), gen_random_uuid(), now(), NULL, "
    "%(title)s, %(event_type)s, %(tags)s, %(starts_at)s, %(ends_at)s, 'Asia/Shanghai', "
    "gen_random_uuid(), %(capacity)s, %(require_approval)s, %(allow_waitlist)s, "
    "%(deadline)s, %(opened)s, %(speakers)s::jsonb, "
    "%(cover)s, 'registration_open', now(), gen_random_uuid(), "
    "0, 0, 0, 0, 0, NULL, NULL, NULL, NULL, NULL"
    ")"
)

INSERT_PARAMS = {
    "title": "2026 春季产业协同供需对接会",
    "event_type": "bootcamp",
    "tags": ["智能制造", "供应链协同"],
    "starts_at": "2026-03-10T13:30:00+08:00",
    "ends_at": "2026-03-10T17:30:00+08:00",
    "capacity": 120,
    "require_approval": True,
    "allow_waitlist": True,
    "deadline": "2026-03-09T18:00:00+08:00",
    "opened": "2026-03-01T10:00:00+08:00",
    "speakers": '[{"name": "示例讲师甲", "role": "speaker", "org_name": "示例智能科技"}]',
    "cover": "https://media.example-space.com/events/2026-spring-cover.png",
}


def _drop_roles(cur) -> None:
    """幂等清理临时角色：先撤销 schema 依赖，再 DROP。

    DDL 里 GRANT USAGE ON SCHEMA public 会给角色留下权限依赖，
    直接 DROP ROLE 会报 DependentObjectsStillExist，所以先 REVOKE。
    """
    for role in (COMPUTE_ROLE, APP_ROLE):
        try:
            cur.execute("REVOKE ALL ON SCHEMA public FROM " + role)
        except Exception:  # noqa: BLE001
            pass
        try:
            cur.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM " + role)
        except Exception:  # noqa: BLE001
            pass
    for role in (COMPUTE_ROLE, APP_ROLE):
        cur.execute("DROP ROLE IF EXISTS " + role)


def _expect_reject(label, cur, sql, params=None, failures=None):
    """执行一条本应被拒绝的语句；被拒返回 True 并打印首行错误。"""
    try:
        cur.execute(sql, params or {})
        log("  [FAIL] %s 本应被拒绝，却成功了（不应发生）" % label)
        if failures is not None:
            failures.append("%s 本应被拒绝却成功" % label)
        return False
    except Exception as exc:  # noqa: BLE001
        msg = str(exc).splitlines()[0]
        log("  [OK] %s 被拒绝：%s" % (label, msg))
        return True


def _expect_ok(label, cur, sql, params=None, failures=None):
    try:
        cur.execute(sql, params or {})
        log("  [OK] %s 成功" % label)
        return True
    except Exception as exc:  # noqa: BLE001
        msg = str(exc).splitlines()[0]
        log("  [FAIL] %s 被误拦：%s" % (label, msg))
        if failures is not None:
            failures.append("%s 被误拦：%s" % (label, msg))
        return False


def main() -> int:
    url = os.environ.get("PG16_URL", "").strip()
    if not url:
        log("[pg16] 未设置 PG16_URL，跳过数据库层验证（本机无库环境下的正常行为）")
        log("[pg16] 设置示例：PG16_URL=postgresql://<user>:<password>@<host>:<port>/<db>")
        return 0

    try:
        import psycopg
    except ImportError:
        log("[pg16] 未安装 psycopg，跳过数据库层验证")
        return 0

    ddl = render_full_ddl(TABLE, COMPUTE_ROLE, APP_ROLE)
    failures = []
    conn = psycopg.connect(url, autocommit=True)
    try:
        with conn.cursor() as cur:
            log("[pg16] 版本与扩展：")
            cur.execute("select version()")
            log("  " + cur.fetchone()[0])
            cur.execute("select extname, extversion from pg_extension order by extname")
            log("  extensions: " + ", ".join("%s %s" % (n, v) for n, v in cur.fetchall()))

            log("[pg16] 清理环境（幂等）：")
            cur.execute("DROP TABLE IF EXISTS " + TABLE)
            _drop_roles(cur)
            log("  已清理旧的测试表与临时角色")

            log("[pg16] 建表（字典生成的 DDL，含角色/触发器/最小授权）：")
            cur.execute(ddl)
            log("  DDL 执行成功（角色 + 表 + 索引 + 触发器 + 授权）")

            log("[pg16] 插入一条测试活动（超级用户写入，触发器对超管放行）：")
            cur.execute(INSERT_SQL, INSERT_PARAMS)
            log("  INSERT 成功")

            # ── 4. 负向-列权限层：应用角色无计算列 UPDATE 权限 ────────
            log("[pg16] [负向-列权限层] 应用角色直接 UPDATE 计算列：")
            cur.execute("SET ROLE " + APP_ROLE)
            _expect_reject("应用角色裸写 attended_count", cur,
                           "UPDATE " + TABLE + " SET attended_count = %(v)s", {"v": 999}, failures)
            cur.execute("RESET ROLE")

            # ── 5. 负向-触发器层：最坏误配 + 旧会话开关也绕不过 ────────
            log("[pg16] [负向-触发器层] 模拟最坏误配：先给应用角色临时授予计算列 UPDATE，")
            log("  再由应用角色 SET event.allow_computed_write = 'on'（旧版开关）后写计算列：")
            cur.execute("GRANT UPDATE (%s) ON %s TO %s" % (COMPUTED_COL_LIST, TABLE, APP_ROLE))
            log("  已临时授予应用角色计算列 UPDATE（此刻唯一的防线就是触发器）")
            cur.execute("SET ROLE " + APP_ROLE)
            # 应用角色自行开启旧版会话开关（证明：能 SET 成功，但完全无效）
            cur.execute("SET event.allow_computed_write = 'on'")
            cur.execute("SELECT current_setting('event.allow_computed_write', true)")
            log("  应用角色已成功 SET 旧开关 event.allow_computed_write = %r（旧开关本身不拦 SET）"
                % cur.fetchone()[0])
            for col in COMPUTED_COLUMNS:
                _expect_reject("应用角色在旧开关为 on 时写 %s" % col, cur,
                               "UPDATE " + TABLE + " SET " + col + " = %(v)s", {"v": 999}, failures)
            cur.execute("RESET ROLE")

            # ── 6. 正向：计算角色写计算列成功 ─────────────────────────
            log("[pg16] [正向] SET ROLE %s 后写计算列：" % COMPUTE_ROLE)
            cur.execute("SET ROLE " + COMPUTE_ROLE)
            _expect_ok("计算角色写三个计算列", cur,
                       "UPDATE " + TABLE + " SET attended_count = 86, "
                       "onsite_match_request_count = 34, post_event_opportunity_count = 12",
                       None, failures)
            cur.execute("RESET ROLE")
            cur.execute("SELECT attended_count, onsite_match_request_count, "
                        "post_event_opportunity_count FROM " + TABLE)
            row = cur.fetchone()
            log("  写入后读回：attended=%s match=%s opportunity=%s" % row)
            if row != (86, 34, 12):
                failures.append("计算角色写入后的值与预期不符：%s" % (row,))

            # ── 7. 应用角色写业务字段成功（触发器不误伤业务列）────────
            log("[pg16] [正向] 应用角色写业务字段 title：")
            cur.execute("SET ROLE " + APP_ROLE)
            _expect_ok("应用角色写业务字段 title", cur,
                       "UPDATE " + TABLE + " SET title = %(v)s",
                       {"v": "2026 春季产业协同供需对接会（改期）"}, failures)
            cur.execute("RESET ROLE")

            # ── 8. 非法枚举被 CHECK 拒绝 ──────────────────────────────
            log("[pg16] [负向] 非法枚举被 CHECK 约束拒绝：")
            cur.execute("SET ROLE " + COMPUTE_ROLE)
            for column, value, label in (
                ("status", "archived", "非法状态"),
                ("event_type", "webinar", "非法类型"),
            ):
                _expect_reject(label, cur,
                               "UPDATE " + TABLE + " SET " + column + " = %(v)s", {"v": value}, failures)
            cur.execute("RESET ROLE")

            # ── 9. 清理 ───────────────────────────────────────────────
            log("[pg16] 清理：")
            cur.execute("DROP TABLE IF EXISTS " + TABLE)
            _drop_roles(cur)
            log("  已删除测试表与两个临时角色")
    finally:
        conn.close()

    if failures:
        log("[pg16] 失败项：")
        for f in failures:
            log("  - " + f)
        return 1
    log("[pg16] 全部数据库层断言通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
