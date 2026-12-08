#!/usr/bin/env python3
"""负向验证：pg16_verify.py 在中途失败时，是否真的没有留下任何临时对象。

用法：
    PG16_URL=postgresql://<admin>:<password>@<host>:<port>/<db> \
        python scripts/pg16_fault_cleanup.py

为什么需要这个脚本：正常路径的清理只证明「成功时干净」，评审关心的是**异常路径**。
本脚本刻意制造一次真实失败：

  1. 用 PG16_URL 的账号建一个只能建角色、不能在 public 建表的临时登录角色（随机名）；
  2. 以该角色身份运行 scripts/pg16_verify.py —— 它会走到建表 DDL 时被拒绝（权限不足）；
  3. 断言子进程确实以非 0 退出，且失败原因是权限；
  4. 用原账号查 pg_roles，统计 event_compute_writer_% / event_app_role_% / event_app_login_%
     三个前缀的残留数量，期望 **0**；同时确认测试表不存在；
  5. 删除本脚本自己建的临时登录角色。

退出码：0 = 失败被真实触发且零残留；1 = 有残留或子进程没有按预期失败；2 = 缺依赖/未设置 PG16_URL（SKIP）。
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from pg16_verify import TABLE_PREFIX, _first_line, _redact_url, _validate_url  # noqa: E402

PREFIXES = ("event_compute_writer_%", "event_app_role_%", "event_app_login_%")


def log(msg: str) -> None:
    print(msg, flush=True)


def _residue(cur) -> list:
    cur.execute("select rolname from pg_roles where rolname like any(%s) order by 1",
                (list(PREFIXES),))
    return [row[0] for row in cur.fetchall()]


def _prefix_tables(cur) -> list:
    """本模式下所有以验证表前缀开头的表（基线里可能有别人建的表，绝不删除）。"""
    cur.execute("select tablename from pg_tables where schemaname = current_schema()"
                " and tablename like %s order by 1", (TABLE_PREFIX + "%",))
    return [row[0] for row in cur.fetchall()]


def _subprocess_url(admin_url: str, role: str, password: str) -> str:
    """把 admin 连接串的用户名/口令换成临时登录角色，其余（host/port/db）保持不变。"""
    parts = urlsplit(admin_url)
    netloc = "%s:%s@%s" % (role, quote(password, safe=""), parts.hostname or "")
    if parts.port:
        netloc += ":%d" % parts.port
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, ""))


def _pick_runner(cur):
    """选一个未被占用的随机 runner 名：撞名只换后缀重试，绝不删除既有角色。"""
    for _attempt in range(3):
        name = "event_neg_runner_" + secrets.token_hex(4)
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,))
        if cur.fetchone() is None:
            return name
        log("[fault] 候选 runner 名已被占用：%s —— 不删除既有角色，换下一个随机后缀" % name)
    raise RuntimeError("连续三次生成的 runner 名均已被占用，放弃（未删除任何角色）")


def main() -> int:
    url = os.environ.get("PG16_URL", "").strip()
    if not url:
        log("[fault] 未设置 PG16_URL，跳过异常路径清理验证（退出码 2 = SKIP）")
        return 2
    ok_url, why = _validate_url(url)
    if not ok_url:
        log("[fault] FAIL：PG16_URL 形态校验未通过 —— %s" % why)
        return 1
    try:
        import psycopg
    except ImportError:
        log("[fault] 未安装 psycopg，跳过（退出码 2 = SKIP）")
        return 2

    runner = None
    runner_pwd = secrets.token_urlsafe(18)
    runner_created = False
    conn = None
    rc = 1
    try:
        conn = psycopg.connect(url, autocommit=True)
        with conn.cursor() as cur:
            base_tables = _prefix_tables(cur)
            log("[fault] 起始基线：以 %s 开头的表 %d 个（不删除任何既有表）"
                % (TABLE_PREFIX, len(base_tables)))
            runner = _pick_runner(cur)
            before = _residue(cur)
            log("[fault] 起始状态：三个前缀的残留角色 %d 个" % len(before))
            if before:
                log("[fault] FAIL：起始状态就不干净（%s），先清理环境再跑" % ", ".join(before))
                return 1

            # 刻意造的「半权」身份：能建角色（所以临时角色会被创建），但不能建表
            cur.execute("CREATE ROLE %s LOGIN CREATEROLE PASSWORD %s" % (runner, _lit(cur, runner_pwd)))
            runner_created = True
            log("[fault] 已建临时登录角色 %s（LOGIN + CREATEROLE，无建表权；口令随机且不回显；created=True）" % runner)

        child_url = _subprocess_url(url, runner, runner_pwd)
        env = dict(os.environ)
        env["PG16_URL"] = child_url
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        log("[fault] 以该角色运行 pg16_verify.py（预期在建表 DDL 处失败）：")
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "pg16_verify.py")],
            cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
        )
        out = proc.stdout or ""
        for line in out.splitlines():
            log("    | " + line)
        log("[fault] 子进程退出码 = %d（期望非 0）" % proc.returncode)
        if proc.returncode == 0:
            log("[fault] FAIL：pg16_verify 在权限不足的连接下竟以 0 退出，失败路径没有被触发")
            return 1
        lowered = out.lower()
        expected_failures = ("permission denied", "no schema has been selected", "must be owner")
        if not any(key in lowered for key in expected_failures):
            log("[fault] FAIL：子进程失败原因不是预期的权限/归属错误，需人工看清上面的输出")
            return 1
        if "残留检查" not in out:
            log("[fault] FAIL：子进程没有走 finally 清理（输出里没有残留检查），异常路径未验证")
            return 1

        with conn.cursor() as cur:
            left = _residue(cur)
            new_tables = sorted(set(_prefix_tables(cur)) - set(base_tables))
            log("[fault] 失败后的残留检查：")
            log("    SELECT rolname FROM pg_roles WHERE rolname LIKE 'event_compute_writer_%' 等三个前缀"
                + " -> " + str(len(left)) + " 个（期望 0）")
            if left:
                log("    残留角色：" + ", ".join(left))
            log("    以 %s 开头的表新增 %d 个（期望 0；基线 %d 个原样保留）"
                % (TABLE_PREFIX, len(new_tables), len(base_tables)))
            if new_tables:
                log("    新增的表：" + ", ".join(new_tables))
            if not left and not new_tables:
                log("[fault] PASS：真实失败已被触发，且异常路径清理干净（角色与表均零残留）")
                rc = 0
            else:
                log("[fault] FAIL：异常路径留下了对象，需要修 finally 清理")
                rc = 1
    except Exception as exc:  # noqa: BLE001
        log("[fault] FAIL：脚本自身异常：%s" % _first_line(exc))
        rc = 1
    finally:
        if conn is not None:
            try:
                import psycopg as _pg
                admin = _pg.connect(url, autocommit=True)
                with admin.cursor() as cur2:
                    if runner_created and runner:
                        cur2.execute("DROP ROLE IF EXISTS " + runner)
                        log("[fault] 已删除本脚本的临时登录角色（本次自建，created=True）")
                    else:
                        log("[fault] 本次未创建临时登录角色，未发任何 DROP ROLE")
                admin.close()
            except Exception as exc:  # noqa: BLE001
                log("[fault] 删除临时登录角色失败：%s" % _first_line(exc))
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
    return rc


def _lit(cur, value: str) -> str:
    """用服务端 quote_literal 生成口令字面量，避免手工拼引号。"""
    cur.execute("SELECT quote_literal(%s)", (value,))
    return cur.fetchone()[0]


if __name__ == "__main__":
    raise SystemExit(main())
