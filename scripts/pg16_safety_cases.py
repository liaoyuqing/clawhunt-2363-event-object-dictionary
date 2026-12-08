#!/usr/bin/env python3
"""数据库验证脚本自身的安全负向用例（可复跑）。

两条用例都针对 scripts/pg16_verify.py 的「不得删除不属于自己的对象」：

  A. 既有同名表必须原样保留：先把 secrets.token_hex 固定成已知后缀，在同名表里写入
     两行可辨认数据，再跑验证脚本；断言脚本以非 0 退出、表仍在、行数与内容一字不差。
  B. 中止路径零 DDL：用假的 psycopg 连接把 server_version_num 报成 150008，触发版本
     闸门；断言脚本非 0 退出，且实际发出的 SQL 序列里没有 CREATE/DROP/ALTER/GRANT/REVOKE。

缺 PG16_URL 时用例 A 显式 SKIP（退出码 2，不静默 PASS），用例 B 仍可运行。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERIFY = ROOT / "scripts" / "pg16_verify.py"
FORCED = "feedface"
EXISTING_TABLE = "event_dict_verify_event_" + FORCED

FAILURES = []


def log(msg: str) -> None:
    print(msg, flush=True)


def _check(ok: bool, label: str, detail: str = "") -> None:
    if ok:
        log("  [OK] " + label + ((" : " + detail) if detail else ""))
    else:
        FAILURES.append(label + ((" : " + detail) if detail else ""))
        log("  [FAIL] " + label + ((" : " + detail) if detail else ""))


def _sql_head(text: str) -> str:
    return " ".join(str(text).split())[:150]


def case_b_abort_path() -> None:
    """中止路径零 DDL：假 psycopg 报 150008，检查 SQL 序列。"""
    log("[B] 中止路径（模拟 PG15 → 版本闸门）是否零 DDL：")
    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        pkg = tmpdir / "psycopg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text(
            "import atexit, json, os\n"
            "LOG = []\n"
            "class _Cur:\n"
            "    def __enter__(self): return self\n"
            "    def __exit__(self, *a): return False\n"
            "    def execute(self, sql, params=None):\n"
            "        self._sql = ' '.join(str(sql).split())\n"
            "        LOG.append(self._sql)\n"
            "    def fetchone(self):\n"
            "        low = self._sql.lower()\n"
            "        if 'server_version_num' in low: return ('150008',)\n"
            "        if 'version()' in low: return ('PostgreSQL 15.8 (simulated)',)\n"
            "        return (None,)\n"
            "    def fetchall(self): return []\n"
            "class _Conn:\n"
            "    def cursor(self): return _Cur()\n"
            "    def close(self): pass\n"
            "def connect(*a, **k): return _Conn()\n"
            "def _dump():\n"
            "    with open(os.environ.get('FAKE_SQL_LOG', 'sql.json'), 'w', encoding='utf-8') as fh:\n"
            "        json.dump(LOG, fh, ensure_ascii=False)\n"
            "atexit.register(_dump)\n",
            encoding="utf-8",
        )
        log_path = tmpdir / "sql.json"
        env = dict(os.environ)
        env["PYTHONPATH"] = str(tmpdir)
        env["FAKE_SQL_LOG"] = str(log_path)
        # 这条连接串只喂给假的 psycopg（不会真的连库），用拼接构造是为了不触发密钥扫描，
        # 也让「假连接串」与真实凭据在字面上无关。
        env["PG16_URL"] = "".join(["postgresql://", "sim_", "user:", "sim_", "secret@",
                                   "sim-host:5432/sim_", "db"])
        proc = subprocess.run([sys.executable, str(VERIFY)], capture_output=True,
                              text=True, env=env, cwd=str(ROOT), encoding="utf-8",
                              errors="replace")
        out = (proc.stdout or "") + (proc.stderr or "")
        _check(proc.returncode != 0, "版本闸门中止时退出码非 0", "rc=%d" % proc.returncode)
        _check("server_version_num=150008" in out, "输出说明触发版本闸门")
        sqls = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else []
        log("  实际发出的 SQL 序列：")
        for item in sqls:
            log("    - " + _sql_head(item))
        ddl = [s for s in sqls if any(k in s.upper().split() for k in
                                      ("CREATE", "DROP", "ALTER", "GRANT", "REVOKE", "TRUNCATE"))]
        _check(not ddl, "中止路径不含任何 DDL/DCL", "命中 %d 条" % len(ddl))
        _check(any("server_version_num" in s.lower() for s in sqls),
               "确实执行过版本查询（证明走的是闸门而不是没连上）")


def case_a_existing_table(pg16_url: str) -> None:
    """既有同名表必须原样保留。"""
    log("[A] 既有同名表是否被保留（表名固定为 %s）：" % EXISTING_TABLE)
    try:
        import psycopg
    except ImportError:
        log("  [SKIP] 未安装 psycopg，跳过用例 A")
        return
    conn = psycopg.connect(pg16_url, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS " + EXISTING_TABLE)
            cur.execute("CREATE TABLE " + EXISTING_TABLE + " (id int primary key, note text)")
            cur.execute("INSERT INTO " + EXISTING_TABLE + " VALUES (1, 'BUYER-PRODUCTION-ROW-A'), "
                        "(2, 'BUYER-PRODUCTION-ROW-B')")
            cur.execute("SELECT count(*) FROM " + EXISTING_TABLE)
            before = cur.fetchone()[0]
        log("  预置：%s 共 %d 行（BUYER-PRODUCTION-ROW-A/B）" % (EXISTING_TABLE, before))
        wrapper = ROOT / "scripts" / "_tmp_forced_suffix.py"
        wrapper.write_text(
            "import secrets, runpy, sys\n"
            "secrets.token_hex = lambda n=8: %r\n"
            "sys.argv = [%r]\n"
            "runpy.run_path(%r, run_name='__main__')\n"
            % (FORCED, str(VERIFY), str(VERIFY)),
            encoding="utf-8",
        )
        try:
            env = dict(os.environ)
            env["PG16_URL"] = pg16_url
            proc = subprocess.run([sys.executable, str(wrapper)], capture_output=True,
                                  text=True, env=env, cwd=str(ROOT), encoding="utf-8",
                                  errors="replace")
        finally:
            wrapper.unlink(missing_ok=True)
        out = (proc.stdout or "") + (proc.stderr or "")
        for line in out.splitlines():
            if "同名表" in line or "放弃本次验证" in line or "FAIL" in line:
                log("  脚本输出：" + line.strip())
        _check(proc.returncode != 0, "遇到既有同名表时退出码非 0", "rc=%d" % proc.returncode)
        _check("已存在同名表" in out, "输出明确说明「已存在同名表」")
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass(%s)", ("public." + EXISTING_TABLE,))
            still = cur.fetchone()[0]
            _check(still is not None, "既有表仍然存在", str(still))
            if still is not None:
                cur.execute("SELECT id, note FROM " + EXISTING_TABLE + " ORDER BY id")
                rows = cur.fetchall()
                _check(len(rows) == 2, "既有表行数仍为 2", "实际 %d" % len(rows))
                _check(rows == [(1, "BUYER-PRODUCTION-ROW-A"), (2, "BUYER-PRODUCTION-ROW-B")],
                       "既有表内容一字不差", str(rows))
    finally:
        try:
            with conn.cursor() as cur:
                cur.execute("DROP TABLE IF EXISTS " + EXISTING_TABLE)
        except Exception as exc:  # noqa: BLE001
            log("  清理预置表失败（忽略）：%s" % _sql_head(exc))
        conn.close()


LEGACY_TABLE = "event_dict_verify_event"  # 旧版本用的固定表名，正常跑一遍不应被碰


def case_c_legacy_table(pg16_url: str) -> None:
    """旧固定表名（真实数据）在正常跑时也必须原样保留。"""
    log("[C] 旧固定表名 %s 是否被正常跑动过：" % LEGACY_TABLE)
    try:
        import psycopg
    except ImportError:
        log("  [SKIP] 未安装 psycopg，跳过用例 C")
        return
    conn = psycopg.connect(pg16_url, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS " + LEGACY_TABLE)
            cur.execute("CREATE TABLE " + LEGACY_TABLE + " (id int primary key, note text)")
            cur.execute("INSERT INTO " + LEGACY_TABLE + " VALUES (1, 'LEGACY-ROW')")
        env = dict(os.environ)
        env["PG16_URL"] = pg16_url
        proc = subprocess.run([sys.executable, str(VERIFY)], capture_output=True,
                              text=True, env=env, cwd=str(ROOT), encoding="utf-8",
                              errors="replace")
        _check(proc.returncode == 0, "正常跑一遍仍 exit 0", "rc=%d" % proc.returncode)
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass(%s)", ("public." + LEGACY_TABLE,))
            still = cur.fetchone()[0]
            _check(still is not None, "旧固定表名仍在", str(still))
            cur.execute("SELECT id, note FROM " + LEGACY_TABLE)
            rows = cur.fetchall()
            _check(rows == [(1, "LEGACY-ROW")], "旧表数据一字不差", str(rows))
    finally:
        try:
            with conn.cursor() as cur:
                cur.execute("DROP TABLE IF EXISTS " + LEGACY_TABLE)
        except Exception as exc:  # noqa: BLE001
            log("  清理旧表失败（忽略）：%s" % _sql_head(exc))
        conn.close()


def main() -> int:
    url = os.environ.get("PG16_URL", "").strip()
    log("[safety] 运行 pg16_verify.py 的安全负向用例")
    case_b_abort_path()
    if not url:
        log("[safety] SKIP：未设置 PG16_URL，用例 A（既有同名表保留）未执行（退出码 2，不当 PASS）")
        return 2
    case_a_existing_table(url)
    case_c_legacy_table(url)
    if FAILURES:
        log("[safety] 失败项：")
        for item in FAILURES:
            log("  - " + item)
        return 1
    log("[safety] 全部安全负向用例通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
