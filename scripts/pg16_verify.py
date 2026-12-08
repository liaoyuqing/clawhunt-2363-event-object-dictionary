#!/usr/bin/env python3
"""在 PostgreSQL 16 上实测「系统计算字段不可手填」的数据库层强制点。

用法：
    PG16_URL=postgresql://<user>:<password>@<host>:<port>/<db> python scripts/pg16_verify.py

连接串只从环境变量读，**不写进仓库、不写进日志、不打印**。缺环境变量时脚本跳过并退出码 0，
输出里说明「未执行数据库层验证」，便于在无库环境里跑全套一键复跑。

安全模型（本脚本验证的核心，也是授权模型本身的自证）：
  系统计算列的写权限由「数据库角色隶属」强制，而不是会话级开关。
  只有 event_compute_writer（本脚本用随机后缀的临时角色）的成员可写计算列。
  触发器用 pg_has_role(current_user, '<compute_writer>', 'USAGE') 判定：
  - current_user 是「当前有效角色」，SET ROLE 之后随之变化；
  - USAGE 等价于「是成员 or 可 SET ROLE 进入」——这正是授权模型的边界：
    **任何被授予 event_compute_writer 成员资格的角色都可 SET ROLE 进入并写计算列**，
    这是设计本意（计算任务专用），而不是漏洞；
  - 因此关键不变量是：**应用登录角色/应用角色都不是 event_compute_writer 的成员**，
    它们无法 SET ROLE 自提权。本脚本用真实负向用例证明这一点。
  信任边界：拥有 superuser / CREATEROLE 的 DBA 可以随意建角色、改触发器，属运维信任边界，
  不在本单的应用层防护范围内（本脚本自身正是以 superuser 建临时角色来演示）。

连接串与运行前提：
  - PG16_URL 先做形态校验（scheme 必须是 postgresql/postgres、必须有主机与库名），
    不合法直接以非 0 退出并解释原因，**不静默跳过**；任何输出里的口令一律隐去；
  - 连上后硬断言 server_version_num >= 160000，不是 PG16 就中止（本单判据只在 PG16 成立）；
  - 无论正常结束、断言失败还是中途抛错，finally 统一幂等清理（DROP TABLE IF EXISTS +
    DROP 三个临时角色），清理后立即查 pg_roles 证明零残留；清理自身失败只记日志，
    不掩盖原始失败。

临时角色的安全（可预测名 → 随机名 + 碰撞处理）：
  - 角色名后缀由 secrets.token_hex(4) 生成，每次运行不同，避免可预测性；
  - 建角色前先查 pg_roles：若同名角色已存在（上一轮异常残留），先按
    「REVOKE → DROP」顺序清理再重建；三次候选均冲突则报错退出；
  - 清理顺序固定为：DROP TABLE → REVOKE schema/成员 → DROP 登录角色 → DROP 业务角色。

实测内容：
  1. 用随机后缀建三个临时角色（跑完全部 DROP，不污染共享库）：
     <cw> 计算任务角色、<app> 应用角色、<login> 应用登录角色（NOLOGIN）；
     并断言 app/login 都不是 cw 的成员；
  2. 用字典生成的 DDL 建表（含触发器、表级最小授权；DDL 幂等创建 cw/app）；
  3. 插入一条活动；
  4. [负向-列权限层] 应用角色 UPDATE 计算列 → permission denied（无列级 UPDATE 权限）；
  5. [负向-触发器层] 先给应用角色临时授予计算列 UPDATE（模拟最坏误配），
     应用角色再 SET event.allow_computed_write = 'on'（旧开关能 SET、但无效），
     然后 UPDATE 计算列 → 仍被触发器拒绝，证明会话开关无法绕过角色强制；
  6. [负向-自提权] 应用登录角色 SET ROLE 应用角色（成员，允许）→ 再 SET ROLE 计算角色
     → permission denied（证明未授权角色无法靠 SET ROLE 自提权）；
  7. [正向] SET ROLE 计算角色后写计算列 → 成功；
  8. 应用角色 UPDATE 业务字段（title）→ 成功（触发器只拦计算列，不误伤业务字段）；
  9. 应用/计算角色写非法状态、非法类型 → 被 CHECK 约束拒绝；
 10. 清理：DROP TABLE + 按序 DROP 三个临时角色（幂等，先 REVOKE 再 DROP）。
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from event_dict.sql import render_full_ddl  # noqa: E402

TABLE = "event_dict_verify_event"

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


def _role_exists(cur, name: str) -> bool:
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,))
    return cur.fetchone() is not None


def _pick_roles(cur):
    """生成随机后缀的三个临时角色名；若同名已存在则先安全清理。

    返回 (compute_role, app_role, app_login_role)。三次候选仍冲突则抛错。
    """
    for _attempt in range(3):
        suffix = secrets.token_hex(4)
        cw = "event_compute_writer_" + suffix
        app = "event_app_role_" + suffix
        login = "event_app_login_" + suffix
        existing = [r for r in (cw, app, login) if _role_exists(cur, r)]
        if not existing:
            return cw, app, login
        log("[pg16] 检测到同名角色残留（上一轮异常退出）：%s，按序清理后重建" % ", ".join(existing))
        _drop_roles(cur, cw, app, login)
    raise RuntimeError("连续三次生成的临时角色名均与现存角色冲突，放弃本次验证")


def _drop_roles(cur, compute_role=None, app_role=None, app_login=None) -> None:
    """幂等清理临时角色：先撤销 schema/成员依赖，再 DROP（严格按序）。

    三个名字都允许为 None（失败发生在建角色之前时就是如此），None 一律跳过，
    这样异常路径调用清理也不会因为拼接 SQL 报错而掩盖原始失败。

    顺序：REVOKE 成员(app FROM login) → REVOKE schema → DROP login → DROP app → DROP cw。
    GRANT USAGE ON SCHEMA public 会给角色留下依赖，直接 DROP ROLE 会报
    DependentObjectsStillExist，所以先 REVOKE；成员的授予关系也要先撤销。
    """
    if app_role and app_login:
        try:
            cur.execute("REVOKE %s FROM %s" % (app_role, app_login))
        except Exception:  # noqa: BLE001
            pass
    for role in [r for r in (compute_role, app_role, app_login) if r]:
        for stmt in (
            "REVOKE ALL ON SCHEMA public FROM " + role,
            "REVOKE ALL ON ALL TABLES IN SCHEMA public FROM " + role,
        ):
            try:
                cur.execute(stmt)
            except Exception:  # noqa: BLE001
                pass
    for role in [r for r in (app_login, app_role, compute_role) if r]:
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


def _first_line(exc) -> str:
    """异常信息只取第一行，避免多行 traceback 刷屏。"""
    return str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__


def _redact_url(url: str) -> str:
    """把连接串里的口令换成 ***，只保留判断问题所需的 scheme/host/port/db。"""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = ""
        try:
            if parts.port:
                port = ":%d" % parts.port
        except ValueError:
            port = ":<bad-port>"
        user = parts.username or ""
        netloc = (user + ":***@" if user else "") + host + port
        return urlunsplit((parts.scheme, netloc, parts.path, "", ""))
    except ValueError:
        return "<无法解析的连接串>"


def _validate_url(url: str):
    """形态校验：返回 (是否可用, 原因)。原因里绝不包含口令或原始连接串。"""
    if "://" not in url:
        return False, "缺少 scheme，必须以 postgresql:// 或 postgres:// 开头"
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        return False, "连接串无法解析（%s）" % _first_line(exc)
    if parts.scheme not in ("postgresql", "postgres"):
        return False, "scheme 必须是 postgresql:// 或 postgres://，实际是 %r" % (parts.scheme or "(空)",)
    if not parts.hostname:
        return False, "缺少主机名"
    try:
        parts.port
    except ValueError:
        return False, "端口不是合法整数"
    if not parts.path or parts.path == "/":
        return False, "缺少数据库名（路径为空）"
    return True, ""


def _cleanup(conn, compute_role=None, app_role=None, app_login=None) -> None:
    """幂等清理：测试表 + 三个临时角色，正常/异常路径共用。

    清理本身出错只记日志，绝不掩盖原始失败；角色名可能还是 None，_drop_roles 会跳过。
    清理后立刻查 pg_roles 断言零残留，把结果打进日志（评审可据此复核）。
    """
    if conn is None:
        return
    names = [r for r in (compute_role, app_role, app_login) if r]
    try:
        with conn.cursor() as cur:
            try:
                cur.execute("DROP TABLE IF EXISTS " + TABLE)
                log("[pg16] 清理：DROP TABLE IF EXISTS %s" % TABLE)
            except Exception as exc:  # noqa: BLE001
                log("[pg16] 清理测试表失败（忽略，不掩盖原始失败）：%s" % _first_line(exc))
            if names:
                try:
                    _drop_roles(cur, compute_role, app_role, app_login)
                    log("[pg16] 清理：已删除临时角色 %s（REVOKE 后再 DROP）" % ", ".join(names))
                except Exception as exc:  # noqa: BLE001
                    log("[pg16] 清理临时角色失败（忽略，不掩盖原始失败）：%s" % _first_line(exc))
                try:
                    cur.execute("select rolname from pg_roles where rolname = any(%s) order by 1", (names,))
                    left = [row[0] for row in cur.fetchall()]
                    log("[pg16] 残留检查：%s" % ("pg_roles 中已无这三个角色（零残留）" if not left
                                                else "仍有残留 " + ", ".join(left)))
                except Exception as exc:  # noqa: BLE001
                    log("[pg16] 残留检查失败：%s" % _first_line(exc))
    except Exception as exc:  # noqa: BLE001
        log("[pg16] 清理阶段异常（忽略，不掩盖原始失败）：%s" % _first_line(exc))
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def main() -> int:
    url = os.environ.get("PG16_URL", "").strip()
    if not url:
        log("[pg16] 未设置 PG16_URL，跳过数据库层验证（本机无库环境下的正常行为）")
        log("[pg16] 设置示例：PG16_URL=postgresql://<user>:<password>@<host>:<port>/<db>")
        return 0

    # 形态校验：不合法直接失败（不静默跳过），且只回显脱敏后的连接串
    ok_url, why = _validate_url(url)
    if not ok_url:
        log("[pg16] FAIL：PG16_URL 形态校验未通过 —— %s" % why)
        log("[pg16] 期望形如 postgresql://<user>:<password>@<host>:<port>/<db>；口令不会出现在任何输出中。")
        return 1
    log("[pg16] PG16_URL 形态校验通过：%s" % _redact_url(url))

    try:
        import psycopg
    except ImportError:
        log("[pg16] 未安装 psycopg，跳过数据库层验证（退出码 2 = SKIP，不当成 PASS）")
        return 2

    failures = []
    conn = None
    compute_role = app_role = app_login = None
    try:
        try:
            conn = psycopg.connect(url, autocommit=True)
        except Exception as exc:  # noqa: BLE001
            log("[pg16] FAIL：连接数据库失败：%s" % _first_line(exc))
            return 1
        with conn.cursor() as cur:
            log("[pg16] 版本与扩展：")
            cur.execute("show server_version_num")
            version_num = int(cur.fetchone()[0])
            cur.execute("select version()")
            log("  " + cur.fetchone()[0])
            log("  server_version_num = %d" % version_num)
            if version_num < 160000:
                log("[pg16] FAIL：本单的数据库层判据只在 PostgreSQL 16 及以上成立，当前 "
                    "server_version_num=%d；未做任何写入即中止（不会留下临时对象）。" % version_num)
                return 1
            cur.execute("select extname, extversion from pg_extension order by extname")
            log("  extensions: " + ", ".join("%s %s" % (n, v) for n, v in cur.fetchall()))

            log("[pg16] 清理环境（幂等）：")
            cur.execute("DROP TABLE IF EXISTS " + TABLE)
            # 先把任何历史遗留的同名表/角色清掉（名字随机，正常不会命中）
            compute_role, app_role, app_login = _pick_roles(cur)
            log("  本次随机临时角色：")
            log("    compute_writer = %s" % compute_role)
            log("    app_role       = %s" % app_role)
            log("    app_login      = %s" % app_login)

            log("[pg16] 建表（字典生成的 DDL，含触发器/最小授权；DDL 幂等创建 cw/app）：")
            cur.execute(render_full_ddl(TABLE, compute_role, app_role))
            log("  DDL 执行成功（角色 + 表 + 索引 + 触发器 + 授权）")

            # 应用登录角色（模拟真实应用登录身份），只继承 app_role，绝不继承 compute_writer
            cur.execute("CREATE ROLE %s NOLOGIN" % app_login)
            cur.execute("GRANT %s TO %s" % (app_role, app_login))
            log("[pg16] 已创建应用登录角色 %s，并 GRANT %s TO %s（不授予 %s）"
                % (app_login, app_role, app_login, compute_role))

            # 断言授权模型的关键不变量：非成员关系
            log("[pg16] 授权模型不变量断言（应用侧不得是计算角色成员）：")
            cur.execute("SELECT pg_has_role(%s, %s, 'MEMBER')", (app_role, compute_role))
            app_is_member = cur.fetchone()[0]
            cur.execute("SELECT pg_has_role(%s, %s, 'USAGE')", (app_login, compute_role))
            login_has_usage = cur.fetchone()[0]
            log("  app_role 是 compute_writer 成员？ %s（期望 False）" % app_is_member)
            log("  app_login 对 compute_writer 有 USAGE？ %s（期望 False）" % login_has_usage)
            if app_is_member or login_has_usage:
                failures.append("授权模型不变量被破坏：应用侧竟对计算角色有成员/USAGE 权限")

            log("[pg16] 插入一条测试活动（超级用户写入，触发器对超管放行）：")
            cur.execute(INSERT_SQL, INSERT_PARAMS)
            log("  INSERT 成功")

            # ── 4. 负向-列权限层：应用角色无计算列 UPDATE 权限 ────────
            log("[pg16] [负向-列权限层] 应用角色直接 UPDATE 计算列：")
            cur.execute("SET ROLE " + app_role)
            _expect_reject("应用角色裸写 attended_count", cur,
                           "UPDATE " + TABLE + " SET attended_count = %(v)s", {"v": 999}, failures)
            cur.execute("RESET ROLE")

            # ── 5. 负向-触发器层：最坏误配 + 旧会话开关也绕不过 ────────
            log("[pg16] [负向-触发器层] 模拟最坏误配：先给应用角色临时授予计算列 UPDATE，")
            log("  再由应用角色 SET event.allow_computed_write = 'on'（旧版开关）后写计算列：")
            cur.execute("GRANT UPDATE (%s) ON %s TO %s" % (COMPUTED_COL_LIST, TABLE, app_role))
            log("  已临时授予应用角色计算列 UPDATE（此刻唯一的防线就是触发器）")
            cur.execute("SET ROLE " + app_role)
            cur.execute("SET event.allow_computed_write = 'on'")
            cur.execute("SELECT current_setting('event.allow_computed_write', true)")
            log("  应用角色已成功 SET 旧开关 event.allow_computed_write = %r（旧开关本身不拦 SET）"
                % cur.fetchone()[0])
            for col in COMPUTED_COLUMNS:
                _expect_reject("应用角色在旧开关为 on 时写 %s" % col, cur,
                               "UPDATE " + TABLE + " SET " + col + " = %(v)s", {"v": 999}, failures)
            cur.execute("RESET ROLE")

            # ── 6. 负向-自提权：应用登录角色 SET ROLE 应用角色后，再 SET ROLE 计算角色被拒 ──
            log("[pg16] [负向-自提权] 应用登录角色先 SET ROLE 应用角色（成员，允许），")
            log("  再尝试 SET ROLE 计算角色（非成员，应被拒）：")
            cur.execute("SET SESSION AUTHORIZATION " + app_login)
            cur.execute("SELECT current_user")
            log("  SESSION AUTHORIZATION 后 session_user = %s" % cur.fetchone()[0])
            _expect_ok("应用登录角色 SET ROLE 应用角色（合法继承）", cur,
                       "SET ROLE " + app_role, None, failures)
            cur.execute("SELECT current_user")
            log("  SET ROLE 应用角色后 current_user = %s" % cur.fetchone()[0])
            _expect_reject("应用角色 SET ROLE 计算角色（自提权）", cur,
                           "SET ROLE " + compute_role, None, failures)
            # 确认仍是应用角色，未越权
            cur.execute("SELECT pg_has_role(current_user, %s, 'USAGE')", (compute_role,))
            log("  当前有效角色对计算角色的 USAGE = %s（期望 False）" % cur.fetchone()[0])
            cur.execute("RESET ROLE")
            cur.execute("RESET SESSION AUTHORIZATION")

            log("[pg16] [正向] SET ROLE %s 后写计算列：" % compute_role)
            cur.execute("SET ROLE " + compute_role)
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

            log("[pg16] [正向] 应用角色写业务字段 title：")
            cur.execute("SET ROLE " + app_role)
            _expect_ok("应用角色写业务字段 title", cur,
                       "UPDATE " + TABLE + " SET title = %(v)s",
                       {"v": "2026 春季产业协同供需对接会（改期）"}, failures)
            cur.execute("RESET ROLE")

            log("[pg16] [负向] 非法枚举被 CHECK 约束拒绝：")
            cur.execute("SET ROLE " + compute_role)
            for column, value, label in (
                ("status", "archived", "非法状态"),
                ("event_type", "webinar", "非法类型"),
            ):
                _expect_reject(label, cur,
                               "UPDATE " + TABLE + " SET " + column + " = %(v)s", {"v": value}, failures)
            cur.execute("RESET ROLE")

            log("[pg16] 清理交由 finally 统一执行（正常与异常同一条路径，幂等）")
    finally:
        _cleanup(conn, compute_role, app_role, app_login)

    if failures:
        log("[pg16] 失败项：")
        for f in failures:
            log("  - " + f)
        return 1
    log("[pg16] 全部数据库层断言通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
