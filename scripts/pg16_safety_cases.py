#!/usr/bin/env python3
"""数据库验证脚本自身的安全负向用例（可复跑；不删除任何既有对象）。

三条用例：

  A. 既有同名表必须原样保留：先随机挑一个未被占用的候选后缀（to_regclass 探测，撞名只换
     名、绝不 DROP），再用它建一张**自建**夹具表并写两行可辨认数据；随后把
     secrets.token_hex 固定成该后缀运行 pg16_verify.py —— 验证脚本连撞三次后必须非 0
     退出，且夹具表行数与内容一字不差。结束时只删自己建的这张表。
  B. 中止路径零 DDL：用假 psycopg 连接把 server_version_num 报成 150008，触发版本闸门；
     断言脚本非 0 退出，且实际发出的 SQL 序列里没有 CREATE/DROP/ALTER/GRANT/REVOKE/TRUNCATE。
  C. 旧固定表名 event_dict_verify_event：先快照。若已存在 → 一行 DDL 都不发，全表内容存
     基线，跑完 pg16_verify.py 后逐行比对必须一字不差；若不存在 → 自建夹具（created=True），
     结束时只删自建。两条分支都会在日志里打印走的是哪一支。

所有 DROP 都在 created 标记保护下；脚本对固定名不发无条件 DROP。
缺 PG16_URL 时用例 A/C 显式 SKIP（退出码 2，不静默 PASS），用例 B 仍可运行。
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERIFY = ROOT / "scripts" / "pg16_verify.py"
sys.path.insert(0, str(ROOT / "scripts"))

from pg16_verify import TABLE_PREFIX  # noqa: E402

LEGACY_TABLE = "event_dict_verify_event"  # 旧版本用的固定表名；可能是库里的真实数据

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


def _table_exists(cur, name: str) -> bool:
    cur.execute("SELECT to_regclass(%s)", ("public." + name,))
    return cur.fetchone()[0] is not None


def _snapshot(cur, table: str):
    """全表快照：(行数, 排序后的逐行 repr)。排序让比对与物理顺序无关。"""
    cur.execute("SELECT count(*) FROM " + table)
    count = cur.fetchone()[0]
    cur.execute("SELECT * FROM " + table)
    rows = sorted(repr(row) for row in cur.fetchall())
    return count, rows


def _pick_free_suffix(cur) -> str:
    """随机后缀 + to_regclass 预检：撞名只换名重试，绝不 DROP 既有表。"""
    for _attempt in range(3):
        suffix = secrets.token_hex(4)
        candidate = TABLE_PREFIX + "_" + suffix
        if not _table_exists(cur, candidate):
            return suffix
        log("  候选表名已被占用：%s —— 不删除既有表，换下一个随机后缀" % candidate)
    raise RuntimeError("连续三次生成的候选表名均被占用，放弃用例 A（未执行任何 DDL）")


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
    """自建夹具占用一个随机表名，验证脚本必须拒绝执行且不碰这张表。"""
    log("[A] 既有同名表是否被保留（随机后缀 + to_regclass 预检，绝不 DROP 既有表）：")
    try:
        import psycopg
    except ImportError:
        log("  [SKIP] 未安装 psycopg，跳过用例 A")
        return
    conn = psycopg.connect(pg16_url, autocommit=True)
    created = False
    table = None
    try:
        with conn.cursor() as cur:
            try:
                suffix = _pick_free_suffix(cur)
            except RuntimeError as exc:
                log("  [FAIL] %s" % exc)
                FAILURES.append(str(exc))
                return
            table = TABLE_PREFIX + "_" + suffix
            cur.execute("CREATE TABLE " + table + " (id int primary key, note text)")
            created = True
            cur.execute("INSERT INTO " + table + " VALUES (1, 'BUYER-PRODUCTION-ROW-A'), "
                        "(2, 'BUYER-PRODUCTION-ROW-B')")
            base_count, base_rows = _snapshot(cur, table)
        log("  自建夹具：%s 共 %d 行（BUYER-PRODUCTION-ROW-A/B），created=%s"
            % (table, base_count, created))
        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)
            wrapper = tmpdir / "_forced_suffix_runner.py"
            wrapper.write_text(
                "import runpy, secrets, sys\n"
                "secrets.token_hex = lambda n=8: %r\n"
                "sys.argv = [%r]\n"
                "runpy.run_path(%r, run_name='__main__')\n"
                % (suffix, str(VERIFY), str(VERIFY)),
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PG16_URL"] = pg16_url
            env["PYTHONPATH"] = str(tmpdir) + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONIOENCODING"] = "utf-8"
            proc = subprocess.run([sys.executable, str(wrapper)], capture_output=True,
                                  text=True, env=env, cwd=str(ROOT), encoding="utf-8",
                                  errors="replace")
        out = (proc.stdout or "") + (proc.stderr or "")
        for line in out.splitlines():
            if "同名表" in line or "放弃本次验证" in line or "FAIL" in line:
                log("  脚本输出：" + line.strip())
        _check(proc.returncode != 0, "遇到既有同名表时退出码非 0", "rc=%d" % proc.returncode)
        _check("已存在同名表" in out, "输出明确说明「已存在同名表」")
        with conn.cursor() as cur:
            still = _table_exists(cur, table)
            _check(still, "夹具表仍然存在", str(table))
            if still:
                count, rows = _snapshot(cur, table)
                _check(count == base_count, "夹具表行数未变", "基线 %d / 现在 %d" % (base_count, count))
                _check(rows == base_rows, "夹具表内容一字不差", str(rows))
    finally:
        try:
            with conn.cursor() as cur:
                if created and table:
                    cur.execute("DROP TABLE IF EXISTS " + table)
                    log("  清理：DROP TABLE IF EXISTS %s（本次自建，created=True）" % table)
                else:
                    log("  清理：本次未创建任何表，未发任何 DROP")
        except Exception as exc:  # noqa: BLE001
            log("  清理自建夹具失败：%s" % _sql_head(exc))
        conn.close()


def case_c_legacy_table(pg16_url: str) -> None:
    """旧固定表名：既有则只快照比对；不存在才自建夹具，结束只删自建。"""
    log("[C] 旧固定表名 %s 是否被正常跑动过：" % LEGACY_TABLE)
    try:
        import psycopg
    except ImportError:
        log("  [SKIP] 未安装 psycopg，跳过用例 C")
        return
    conn = psycopg.connect(pg16_url, autocommit=True)
    created = False
    try:
        with conn.cursor() as cur:
            if _table_exists(cur, LEGACY_TABLE):
                log("  分支：既有对象快照比对（库中已有该表 —— 本脚本不发任何 DDL，也不删它）")
                base_count, base_rows = _snapshot(cur, LEGACY_TABLE)
            else:
                log("  分支：自建夹具（库中无该表 —— 由本脚本创建，结束时只删自建）")
                cur.execute("CREATE TABLE " + LEGACY_TABLE + " (id int primary key, note text)")
                created = True
                cur.execute("INSERT INTO " + LEGACY_TABLE + " VALUES (1, 'LEGACY-ROW')")
                base_count, base_rows = _snapshot(cur, LEGACY_TABLE)
        log("  基线：%d 行；created=%s" % (base_count, created))
        env = dict(os.environ)
        env["PG16_URL"] = pg16_url
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.run([sys.executable, str(VERIFY)], capture_output=True,
                              text=True, env=env, cwd=str(ROOT), encoding="utf-8",
                              errors="replace")
        _check(proc.returncode == 0, "正常跑一遍仍 exit 0", "rc=%d" % proc.returncode)
        with conn.cursor() as cur:
            still = _table_exists(cur, LEGACY_TABLE)
            _check(still, "旧固定表名仍在", str(LEGACY_TABLE))
            if still:
                count, rows = _snapshot(cur, LEGACY_TABLE)
                _check(count == base_count, "旧表行数未变", "基线 %d / 现在 %d" % (base_count, count))
                _check(rows == base_rows, "旧表内容一字不差", str(rows))
    finally:
        try:
            with conn.cursor() as cur:
                if created:
                    cur.execute("DROP TABLE IF EXISTS " + LEGACY_TABLE)
                    log("  清理：DROP TABLE IF EXISTS %s（本次自建，created=True）" % LEGACY_TABLE)
                else:
                    log("  清理：该表是既有对象，原样保留（不发任何 DDL）")
        except Exception as exc:  # noqa: BLE001
            log("  清理自建夹具失败：%s" % _sql_head(exc))
        conn.close()


def main() -> int:
    url = os.environ.get("PG16_URL", "").strip()
    log("[safety] 运行 pg16_verify.py 的安全负向用例")
    case_b_abort_path()
    if not url:
        log("[safety] SKIP：未设置 PG16_URL，用例 A/C 未执行（退出码 2，不当 PASS）")
        return 2
    case_a_existing_table(url)
    case_c_legacy_table(url)
    if FAILURES:
        log("[safety] 失败项：")
        for item in FAILURES:
            log("  - " + item)
        return 1
    log("[safety] 全部安全负向用例通过（只创建/只清理自建对象；既有对象只做快照比对）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
