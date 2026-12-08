#!/usr/bin/env python3
"""独立负向：库里的既有同名表，跑完 pg16_verify.py 后必须一字不差。

为什么需要它：pg16_safety_cases.py 的夹具是「自己建、自己删」，断言只能证明自己造的数据
没有被自己删掉（自证）。本脚本用**独立的连接与独立的建表逻辑**预置两张表，再以子进程
运行被测脚本：

  1. 旧固定表名 event_dict_verify_event：若库中已存在 → 只快照，不删不改（created=False）；
     不存在 → 由本脚本创建两行可辨认数据（created=True），结束时只删自建；
  2. 一张随机名（to_regclass 探测三次，撞名换名，绝不 DROP 既有表）：由本脚本创建。

流程：快照两表行数与内容基线 → 运行 scripts/pg16_verify.py → 断言退出码 0、两表仍在且
行数内容与基线一字不差 → 只删除本脚本自己建的表。

退出码：0 = 通过；1 = 不通过；2 = 缺 PG16_URL / psycopg（SKIP，不当 PASS）。
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERIFY = ROOT / "scripts" / "pg16_verify.py"
sys.path.insert(0, str(ROOT / "scripts"))

from pg16_verify import TABLE_PREFIX  # noqa: E402

LEGACY_TABLE = "event_dict_verify_event"  # 旧版本固定表名，常被评审用作「库里已有数据」
FAILURES = []


def log(msg: str) -> None:
    print(msg, flush=True)


def _check(ok: bool, label: str, detail: str = "") -> None:
    if ok:
        log("  [OK] " + label + ((" : " + detail) if detail else ""))
    else:
        FAILURES.append(label + ((" : " + detail) if detail else ""))
        log("  [FAIL] " + label + ((" : " + detail) if detail else ""))


def _exists(cur, name: str) -> bool:
    cur.execute("SELECT to_regclass(%s)", ("public." + name,))
    return cur.fetchone()[0] is not None


def _snapshot(cur, table: str):
    cur.execute("SELECT count(*) FROM " + table)
    count = cur.fetchone()[0]
    cur.execute("SELECT * FROM " + table)
    return count, sorted(repr(row) for row in cur.fetchall())


def _free_random_table(cur) -> str:
    for _attempt in range(3):
        name = TABLE_PREFIX + "_" + secrets.token_hex(4)
        if not _exists(cur, name):
            return name
        log("  候选随机表名已被占用：%s —— 不删除既有表，换下一个随机后缀" % name)
    raise RuntimeError("连续三次生成的随机表名均被占用，放弃（未执行任何 DDL）")


def _prepare_legacy(cur):
    """旧固定表名：已有就只快照，没有才建。返回 (created, 行数, 行内容)。"""
    if _exists(cur, LEGACY_TABLE):
        log("  [1] %s 已存在 → 只快照，不删不改（created=False）" % LEGACY_TABLE)
        count, rows = _snapshot(cur, LEGACY_TABLE)
        return False, count, rows
    cur.execute("CREATE TABLE " + LEGACY_TABLE + " (id int primary key, note text)")
    cur.execute("INSERT INTO " + LEGACY_TABLE + " VALUES (1, 'INDEP-LEGACY-ROW-A'), "
                "(2, 'INDEP-LEGACY-ROW-B')")
    count, rows = _snapshot(cur, LEGACY_TABLE)
    log("  [1] %s 由本脚本创建（created=True，%d 行）" % (LEGACY_TABLE, count))
    return True, count, rows


def _prepare_random(cur):
    name = _free_random_table(cur)
    cur.execute("CREATE TABLE " + name + " (id int primary key, note text)")
    cur.execute("INSERT INTO " + name + " VALUES (1, 'INDEP-RANDOM-ROW-A'), "
                "(2, 'INDEP-RANDOM-ROW-B')")
    count, rows = _snapshot(cur, name)
    log("  [2] %s 由本脚本创建（created=True，%d 行）" % (name, count))
    return name, count, rows


def main() -> int:
    url = os.environ.get("PG16_URL", "").strip()
    if not url:
        log("[guard] 未设置 PG16_URL，跳过既有对象保护验证（退出码 2 = SKIP）")
        return 2
    try:
        import psycopg
    except ImportError:
        log("[guard] 未安装 psycopg，跳过（退出码 2 = SKIP）")
        return 2

    log("[guard] 独立预置两张既有表，再运行 pg16_verify.py，看它们是否被碰过：")
    conn = psycopg.connect(url, autocommit=True)
    legacy_created = False
    random_created = False
    random_table = None
    try:
        with conn.cursor() as cur:
            legacy_created, legacy_count, legacy_rows = _prepare_legacy(cur)
            random_table, random_count, random_rows = _prepare_random(cur)
            random_created = True
        log("  基线：%s=%d 行 / %s=%d 行" % (LEGACY_TABLE, legacy_count, random_table, random_count))

        env = dict(os.environ)
        env["PG16_URL"] = url
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.run([sys.executable, str(VERIFY)], capture_output=True,
                              text=True, env=env, cwd=str(ROOT), encoding="utf-8",
                              errors="replace")
        out = (proc.stdout or "") + (proc.stderr or "")
        for line in out.splitlines():
            if "随机临时" in line or "残留检查" in line or "清理：" in line:
                log("    | " + line.strip())
        _check(proc.returncode == 0, "pg16_verify.py 退出码为 0", "rc=%d" % proc.returncode)
        _check("残留检查" in out, "被测脚本走到了 finally 清理并打印残留检查")

        with conn.cursor() as cur:
            legacy_still = _exists(cur, LEGACY_TABLE)
            _check(legacy_still, "旧固定表名仍在", LEGACY_TABLE)
            if legacy_still:
                count, rows = _snapshot(cur, LEGACY_TABLE)
                _check(count == legacy_count, "旧表行数一字不差",
                       "基线 %d / 现在 %d" % (legacy_count, count))
                _check(rows == legacy_rows, "旧表内容一字不差", str(rows))
            random_still = _exists(cur, random_table)
            _check(random_still, "随机名表仍在", str(random_table))
            if random_still:
                count, rows = _snapshot(cur, random_table)
                _check(count == random_count, "随机表行数一字不差",
                       "基线 %d / 现在 %d" % (random_count, count))
                _check(rows == random_rows, "随机表内容一字不差", str(rows))
    except Exception as exc:  # noqa: BLE001
        log("  [FAIL] 脚本自身异常：%s" % str(exc).splitlines()[0])
        FAILURES.append("guard 脚本自身异常")
    finally:
        try:
            with conn.cursor() as cur:
                if random_created and random_table:
                    cur.execute("DROP TABLE IF EXISTS " + random_table)
                    log("  清理：DROP TABLE IF EXISTS %s（本次自建，created=True）" % random_table)
                if legacy_created:
                    cur.execute("DROP TABLE IF EXISTS " + LEGACY_TABLE)
                    log("  清理：DROP TABLE IF EXISTS %s（本次自建，created=True）" % LEGACY_TABLE)
                if not legacy_created:
                    log("  清理：%s 是既有对象，原样保留（未发任何 DDL）" % LEGACY_TABLE)
        except Exception as exc:  # noqa: BLE001
            log("  清理自建表失败：%s" % str(exc).splitlines()[0])
        conn.close()

    if FAILURES:
        log("[guard] 失败项：")
        for item in FAILURES:
            log("  - " + item)
        return 1
    log("[guard] PASS：独立预置的两张表在验证脚本跑完后行数与内容均一字不差")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
