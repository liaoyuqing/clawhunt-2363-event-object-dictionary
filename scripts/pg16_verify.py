#!/usr/bin/env python3
"""在 PostgreSQL 16 上实测「系统计算字段不可手填」的数据库层强制点。

用法：
    PG16_URL=postgresql://<user>:<password>@<host>:<port>/<db> python scripts/pg16_verify.py

连接串只从环境变量读，**不写进仓库**。缺环境变量时脚本跳过并退出码 0，
并在输出里说明「未执行数据库层验证」，便于在无库环境里跑全套一键复跑。

实测内容：
  1. 建表（用字典生成的 DDL）与索引、触发器；
  2. 插入一条活动；
  3. 尝试人工 UPDATE 三个计算列 → 必须被触发器拒绝（AC2 数据库层强制点证据）；
  4. 以系统计算任务身份（SET LOCAL event.allow_computed_write='on'）写入 → 必须成功；
  5. 人工 UPDATE 业务字段（title）→ 必须成功（证明触发器不是一刀切拦死所有 UPDATE）；
  6. 写入非法状态 / 非法类型 → 必须被 CHECK 约束拒绝；
  7. 清理自建表。

表名与列名都是本脚本内的常量（不做外部输入），值一律走命名参数。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from event_dict.sql import render_full_ddl  # noqa: E402

TABLE = "event_dict_verify_event"

COMPUTED_COLUMNS = (
    "attended_count",
    "onsite_match_request_count",
    "post_event_opportunity_count",
)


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

    ddl = render_full_ddl(TABLE)
    failures = []
    conn = psycopg.connect(url, autocommit=True)
    try:
        with conn.cursor() as cur:
            log("[pg16] 版本与扩展：")
            cur.execute("select version()")
            log("  " + cur.fetchone()[0])
            cur.execute("select extname, extversion from pg_extension order by extname")
            log("  extensions: " + ", ".join("%s %s" % (n, v) for n, v in cur.fetchall()))

            log("[pg16] 建表（字典生成的 DDL）：")
            cur.execute("DROP TABLE IF EXISTS " + TABLE)
            cur.execute(ddl)
            log("  CREATE TABLE / INDEX / TRIGGER 均执行成功")

            log("[pg16] 插入一条测试活动：")
            cur.execute(INSERT_SQL, INSERT_PARAMS)
            log("  INSERT 成功")

            # ── 人工写计算列必须被拒绝 ────────────────────────────────
            for column in COMPUTED_COLUMNS:
                try:
                    cur.execute(
                        "UPDATE " + TABLE + " SET " + column + " = %(val)s",
                        {"val": 999},
                    )
                    failures.append("人工写 %s 本应被拒绝，却成功了" % column)
                    log("  [FAIL] 人工写 %s 竟然成功（不应发生）" % column)
                except Exception as exc:  # noqa: BLE001
                    msg = str(exc).splitlines()[0]
                    log("  [OK] 人工写 %s 被拒绝：%s" % (column, msg))

            # ── 系统计算任务身份写入必须成功 ──────────────────────────
            try:
                cur.execute("BEGIN")
                cur.execute("SET LOCAL event.allow_computed_write = 'on'")
                cur.execute(
                    "UPDATE " + TABLE + " SET attended_count = 86, "
                    "onsite_match_request_count = 34, post_event_opportunity_count = 12"
                )
                cur.execute("COMMIT")
                cur.execute(
                    "SELECT attended_count, onsite_match_request_count, "
                    "post_event_opportunity_count FROM " + TABLE
                )
                row = cur.fetchone()
                log("  [OK] 系统计算任务写入成功：attended=%s match=%s opportunity=%s" % row)
                if row != (86, 34, 12):
                    failures.append("系统计算任务写入后的值与预期不符：%s" % (row,))
            except Exception as exc:  # noqa: BLE001
                failures.append("系统计算任务写入被拒：%s" % exc)
                log("  [FAIL] 系统计算任务写入被拒：%s" % exc)

            # ── 人工写业务字段必须成功（证明触发器不是一刀切）────────
            try:
                cur.execute(
                    "UPDATE " + TABLE + " SET title = %(val)s",
                    {"val": "2026 春季产业协同供需对接会（改期）"},
                )
                log("  [OK] 人工写业务字段 title 成功（触发器只拦计算列）")
            except Exception as exc:  # noqa: BLE001
                failures.append("人工写业务字段被误拦：%s" % exc)
                log("  [FAIL] 人工写业务字段被误拦：%s" % exc)

            # ── 非法枚举必须被 CHECK 拒绝 ─────────────────────────────
            for column, value, label in (
                ("status", "archived", "非法状态"),
                ("event_type", "webinar", "非法类型"),
            ):
                try:
                    cur.execute(
                        "UPDATE " + TABLE + " SET " + column + " = %(val)s",
                        {"val": value},
                    )
                    failures.append("%s 本应被 CHECK 约束拒绝，却成功了" % label)
                    log("  [FAIL] %s 竟然成功（不应发生）" % label)
                except Exception as exc:  # noqa: BLE001
                    msg = str(exc).splitlines()[0]
                    log("  [OK] %s 被 CHECK 约束拒绝：%s" % (label, msg))

            # ── 清理 ──────────────────────────────────────────────────
            cur.execute("DROP TABLE IF EXISTS " + TABLE)
            log("[pg16] 已清理自建表 " + TABLE)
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
