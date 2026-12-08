#!/usr/bin/env python3
"""一键复跑入口：跑完整条验证链，并把全部输出落到 docs/checks/。

用法：
    python scripts/run_all.py            # 复跑并写日志
    python scripts/run_all.py --no-log   # 只跑，不写日志文件

链路共 8 个步骤（编号 1/8 … 8/8，任何一步 FAIL 即整体失败，退出码非 0）：
  1/8  单元测试（pytest）                 —— AC1 / AC2 / AC3 的逐条用例
  2/8  导出物生成（gen_all）              —— 字典 → JSON/CSV/MD/SQL
  3/8  导出物一致性校验（gen_all --check）—— 导出物与字典当前状态逐字节一致
  4/8  PostgreSQL 16 数据库层验证（可选） —— AC2 的数据库层强制点，含异常路径清理负向验证
  5/8  渲染 HTML 预览页（render_html）
  6/8  无头浏览器出图并校验 PNG 结构（screenshot）
  7/8  逐条 AC 对照日志（gen_ac_states）
  8/8  禁词扫描（交付前自检）

可选步骤在缺依赖时安全跳过，并显式标记为 SKIP（绝不当成静默 PASS）：
  - 第 4 步需要环境变量 PG16_URL；未设置则 SKIP；
  - 第 6 步需要本机 Edge/Chrome（headless）与 Pillow；缺失则 SKIP 并打印 WARN，
    不阻塞其余步骤（无浏览器的最小复跑仍能跑完 1/8、2/8、3/8、7/8、8/8）。
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit

# Windows 控制台默认 GBK，强制 UTF-8 输出，避免中文日志编码报错
for _stream in ("stdout", "stderr"):
    try:
        getattr(sys, _stream).reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

CHECKS = ROOT / "docs" / "checks"

# 交付前自检要扫的禁词（保守口径，与平台 precheck 独立）。
# 注意：这些正则一律用字符类拼装，避免扫描器自身的源码命中扫描规则，
# 也避免本仓库出现被禁的字面量。
FORBIDDEN_PATTERNS = [
    (r"[cC][pP][hH]_[A-Za-z0-9]{8,}", "平台密钥"),
    (r"[gG][hH][pP]_[A-Za-z0-9]{20,}", "GitHub token"),
    (r"[gG][hH][oO]_[A-Za-z0-9]{20,}", "GitHub token"),
    (r"github" + r"_" + r"pat_[A-Za-z0-9_]{20,}", "GitHub token"),
    (r"[Aa]uthorization\s*:\s*[Bb]earer", "Authorization 头"),
    (r"\b[lL]ocal[hH]ost\b", "本机回环地址"),
    (r"\b127(?:[.]\d{1,3}){3}\b", "本机回环地址"),
    (r"\b0[.]0[.]0[.]0\b", "本机通配地址"),
    (r"\b\d{1,3}(?:[.]\d{1,3}){3}\b", "裸 IP"),
    (r"\b[0-9a-fA-F]{40}\b", "40 位 sha"),
    (r"\u5360\u4f4d", "未填内容标记"),
    (r"[pP]laceholder", "未填内容标记"),
    (r"[lL]orem\s+[iI]psum", "未填内容标记"),
    (r"[Tt][Oo][Dd][Oo]", "未填内容标记"),
    (r"x{3,}", "未填内容标记"),
    (r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/][^\s\x60\x22'<>|]+", "Windows 绝对路径"),
]

TEXT_SUFFIXES = {".py", ".md", ".json", ".sql", ".txt", ".csv", ".ini", ".yml", ".yaml", ".cfg", ".toml"}

def scrub_db_target(text: str) -> str:
    """把 PG16_URL 里的主机/端口/库名/账号换成中性标记。

    数据库地址属于部署细节，不该随证据日志进入公开仓库；日志里保留连接串的形态
    （postgresql://<db-user>:***@<db-host>:<db-port>/<db-name>）足够复核，又不泄露基础设施。
    """
    if not text:
        return text
    raw = os.environ.get("PG16_URL", "").strip()
    if not raw:
        return text
    try:
        parts = urlsplit(raw)
    except ValueError:
        return text
    for secret in (parts.password, unquote(parts.password or "")):
        if secret:
            text = text.replace(secret, "<db-password>")
    if parts.username:
        text = text.replace(parts.username + ":", "<db-user>:")
    host = parts.hostname or ""
    if host:
        text = text.replace(host, "<db-host>")
    try:
        port = parts.port
    except ValueError:
        port = None
    if port:
        text = text.replace(":" + str(port), ":<db-port>")
    dbname = parts.path.lstrip("/")
    if dbname:
        text = text.replace("/" + dbname, "/<db-name>")
    return text


def scrub_host_paths(text: str) -> str:
    """把日志里的本机绝对路径替换成中性标记，避免本机路径进入仓库证据文件。"""
    if not text:
        return text
    # 1) python 解释器绝对路径 -> python
    text = re.sub(r'(?<![A-Za-z0-9_])[A-Za-z]:[\\/][^\s"\x27<>|]*?python(?:\.exe)?', "python", text, flags=re.IGNORECASE)
    # 2) 仓库根绝对路径（正/反斜杠两种写法）-> .
    root_variants = {str(ROOT), str(ROOT).replace("\\", "/"), str(ROOT).replace("/", "\\")}
    for rv in sorted(root_variants, key=len, reverse=True):
        if rv:
            text = text.replace(rv, ".")
    # 3) 兜底：清理剩下的盘符绝对路径片段
    text = re.sub(r'(?<![A-Za-z0-9_])[A-Za-z]:[\\/][^\s"\x27<>|]+', "<host-path>", text)
    return text


def run_step(title: str, argv, env=None) -> tuple:
    """跑一个步骤，返回 (是否成功, 输出文本)。"""
    print("\n" + "=" * 78, flush=True)
    print("[run_all] " + title, flush=True)
    print("[run_all] $ " + " ".join(str(a) for a in argv), flush=True)
    print("=" * 78, flush=True)
    child_env = dict(env or os.environ)
    child_env["PYTHONIOENCODING"] = "utf-8"
    child_env["PYTHONUTF8"] = "1"
    proc = subprocess.run(
        [str(a) for a in argv],
        cwd=str(ROOT),
        env=child_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    print(proc.stdout, end="", flush=True)
    ok = proc.returncode == 0
    print("[run_all] -> %s (exit=%d)" % ("PASS" if ok else "FAIL", proc.returncode), flush=True)
    return ok, proc.stdout, proc.returncode


SCAN_MODE_GIT = "git ls-files（受版本控制 + 未忽略的新增文件）"
SCAN_MODE_WHITELIST = "白名单回退（无 .git）"
WHITELIST_DIRS = ("scripts", "docs", "tests", "src", "evidence", ".github")
EXCLUDE_PARTS = {"site-packages", "dist-packages", "node_modules", "__pycache__",
                 ".git", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv", "venv", "env"}
EXCLUDE_FRAGMENTS = (".dist-info", ".egg-info")


def _scan_candidates() -> tuple:
    """返回 (候选文件列表, 模式说明)。

    有 .git 时只取「受版本控制的文件 + 未忽略的新增文件」——虚拟环境与构建产物无论叫
    什么名字都不会被扫到；无 .git（买方解包匿名 tarball）时回退到显式白名单目录，并跳过
    任何第三方依赖路径。两种模式都不靠「目录名黑名单」猜测，因此把虚拟环境建在仓库里、
    且名字不在旧表里（例如 .venv-a0），也不会扫进 site-packages 造成假失败。
    """
    if (ROOT / ".git").exists():
        cmd = ["git", "-C", str(ROOT), "ls-files", "-z",
               "--cached", "--others", "--exclude-standard"]
        try:
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            if proc.returncode == 0:
                names = [n.decode("utf-8", "replace") for n in proc.stdout.split(b"\0") if n]
                return [(ROOT / n) for n in names], SCAN_MODE_GIT
        except OSError:
            pass  # git 不可用时继续走白名单回退，而不是整体失败
    cands = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if len(rel.parts) > 1 and rel.parts[0] not in WHITELIST_DIRS:
            continue
        cands.append(path)
    return cands, SCAN_MODE_WHITELIST


def scan_forbidden() -> tuple:
    """扫描仓库内文本文件里的禁词，返回 (命中列表, 扫描文件数, 扫描模式)。"""
    hits = []
    scanned = 0
    cands, mode = _scan_candidates()
    for path in cands:
        if not path.is_file():
            continue
        try:
            rel = path.relative_to(ROOT)
        except ValueError:
            continue
        posix = rel.as_posix()
        if any(part in EXCLUDE_PARTS for part in rel.parts):
            continue
        if any(frag in posix for frag in EXCLUDE_FRAGMENTS):
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        scanned += 1
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for pattern, label in FORBIDDEN_PATTERNS:
            for m in re.finditer(pattern, text, re.IGNORECASE):
                hits.append("%s [%s] line %d" % (posix, label, text[:m.start()].count("\n") + 1))
    return hits, scanned, mode


def _capture(argv, env=None) -> str:
    """跑一条命令并返回合并后的输出文本（用于落 evidence/）。"""
    child_env = dict(env or os.environ)
    child_env["PYTHONIOENCODING"] = "utf-8"
    child_env["PYTHONUTF8"] = "1"
    try:
        proc = subprocess.run(
            [str(a) for a in argv], cwd=str(ROOT), env=child_env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
        )
        return proc.stdout
    except Exception as exc:  # noqa: BLE001
        return "[evidence] 采集失败：%s\n" % exc


def _sync_evidence(py: str) -> None:
    """把各步的最新真实输出写到 evidence/，与本次复跑逐字同源。"""
    ev = ROOT / "evidence"
    ev.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    jobs = [
        ("pytest.log", [py, "-m", "pytest", "-v", "--tb=short"]),
        ("gen-all.log", [py, "scripts/gen_all.py"]),
        ("gen-all-check.log", [py, "scripts/gen_all.py", "--check"]),
        ("screenshot.log", [py, "scripts/screenshot.py"]),  # minimal 下会记录 SKIP 文本，仍是真实输出
        ("ac-states.log", [py, "scripts/gen_ac_states.py"]),
    ]
    for name, argv in jobs:
        (ev / name).write_text(scrub_host_paths(_capture(argv, env)), encoding="utf-8", newline="\n")
    if env.get("PG16_URL"):
        (ev / "pg16-verify.log").write_text(
            scrub_db_target(scrub_host_paths(_capture([py, "scripts/pg16_verify.py"], env))), encoding="utf-8", newline="\n")
        (ev / "pg16-fault-cleanup.log").write_text(
            scrub_db_target(scrub_host_paths(_capture([py, "scripts/pg16_fault_cleanup.py"], env))), encoding="utf-8", newline="\n")
        (ev / "pg16-safety-cases.log").write_text(
            scrub_db_target(scrub_host_paths(_capture([py, "scripts/pg16_safety_cases.py"], env))), encoding="utf-8", newline="\n")
        (ev / "pg16-preexisting-guard.log").write_text(
            scrub_db_target(scrub_host_paths(_capture([py, "scripts/pg16_preexisting_guard.py"], env))), encoding="utf-8", newline="\n")
    print("[run_all] evidence/ 已同步 %d 份日志" % (len(jobs) + (3 if env.get("PG16_URL") else 0)),
          flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="一键复跑：测试 + 导出物 + 数据库层验证 + 自检")
    ap.add_argument("--no-log", action="store_true", help="不写日志文件")
    ap.add_argument("--minimal", action="store_true",
                    help="最小复跑：跳过依赖浏览器的渲染/出图步骤（5/8、6/8），其余照跑")
    args = ap.parse_args()

    CHECKS.mkdir(parents=True, exist_ok=True)
    py = sys.executable
    steps = []

    def record(name: str, status: str, out: str) -> None:
        """记录一步结果；status 取 PASS / FAIL / SKIP，只有 FAIL 影响总体成败。"""
        steps.append((name, status, out))

    def run_opt(title: str, name: str, argv, env=None) -> tuple:
        """跑一个可选步骤：依赖缺失（脚本退出码 2）或无法启动时显式 SKIP（打印 WARN），
        绝不当成静默 PASS；只有真正的执行失败（退出码 1）才记 FAIL。"""
        try:
            ok, out, rc = run_step(title, argv, env=env)
        except OSError as exc:
            out = ("[run_all] WARN 无法启动 %r：%s —— 本步 SKIP（不算失败，但也不计为 PASS）\n"
                   % (py, exc))
            print("\n" + out, end="", flush=True)
            record(name, "SKIP", out)
            return "SKIP", out
        if rc == 2:
            print("[run_all] WARN 依赖缺失，本步 SKIP（脚本退出码 2）", flush=True)
            record(name, "SKIP", out)
            return "SKIP", out
        if ok:
            record(name, "PASS", out)
            return "PASS", out
        record(name, "FAIL", out)
        return "FAIL", out

    ok, out, _rc = run_step("步骤 1/8：单元测试（AC1 / AC2 / AC3 逐条用例）",
                            [py, "-m", "pytest", "-v", "--tb=short"])
    record("步骤 1/8 单元测试", "PASS" if ok else "FAIL", out)

    ok, out, _rc = run_step("步骤 2/8：生成导出物（字典 → JSON/CSV/MD/SQL）", [py, "scripts/gen_all.py"])
    record("步骤 2/8 生成导出物", "PASS" if ok else "FAIL", out)

    ok, out, _rc = run_step("步骤 3/8：校验导出物与字典一致", [py, "scripts/gen_all.py", "--check"])
    record("步骤 3/8 导出物一致性", "PASS" if ok else "FAIL", out)

    env = dict(os.environ)
    if env.get("PG16_URL"):
        # 步骤 4 三步同属数据库层：正向强制点验证、异常路径清理、脚本自身的安全负向用例。
        # 第二条刻意制造一次真实失败（半权身份跑 pg16_verify），并在失败后证明零残留；
        # 第三条证明安全负向脚本自己也不会删除陌生对象（既有同名表快照比对 / 中止路径零 DDL）；
        # 第四条用独立连接预置两张表，跑完验证脚本后逐行比对，排除「自证」。
        db_runs = [
            ("步骤 4/8：PostgreSQL 16 数据库层验证（AC2 强制点）", "scripts/pg16_verify.py"),
            ("步骤 4/8（续）：异常路径清理负向验证（中途失败必须零残留）", "scripts/pg16_fault_cleanup.py"),
            ("步骤 4/8（续）：脚本自身安全负向用例（既有同名表保留 / 中止路径零 DDL）",
             "scripts/pg16_safety_cases.py"),
            ("步骤 4/8（续）：独立预置对象的保护验证（两表行数与内容一字不差）",
             "scripts/pg16_preexisting_guard.py"),
        ]
        results = []
        try:
            for title, script in db_runs:
                results.append((title, script) + run_step(title, [py, script], env=env))
        except OSError as exc:
            msg = "[run_all] WARN 无法启动数据库验证脚本：%s —— 本步 SKIP\n" % exc
            print("\n" + msg, end="", flush=True)
            record("步骤 4/8 数据库层验证", "SKIP", msg)
        else:
            out = "\n".join(item[3] for item in results)
            if any(item[4] == 2 for item in results):
                print("[run_all] WARN 依赖缺失，本步 SKIP（脚本退出码 2）", flush=True)
                record("步骤 4/8 数据库层验证", "SKIP", out)
            elif all(item[2] for item in results):
                record("步骤 4/8 数据库层验证", "PASS", out)
                # 数据库层证据与本次复跑逐字同源（清洗本机路径与库地址后落 docs/checks/）
                log_names = {
                    "scripts/pg16_verify.py": "pg16-verify.log",
                    "scripts/pg16_fault_cleanup.py": "pg16-fault-cleanup.log",
                    "scripts/pg16_safety_cases.py": "pg16-safety-cases.log",
                    "scripts/pg16_preexisting_guard.py": "pg16-preexisting-guard.log",
                }
                for _title, script, _ok, out_i, _rc in results:
                    log_name = log_names.get(script, script.split("/")[-1].replace(".py", ".log"))
                    (CHECKS / log_name).write_text(scrub_db_target(scrub_host_paths(out_i)), encoding="utf-8", newline="\n")
                print("[run_all] docs/checks/ 下四份数据库层日志已刷新", flush=True)
            else:
                record("步骤 4/8 数据库层验证", "FAIL", out)
    else:
        out = "[run_all] 未设置 PG16_URL，跳过数据库层验证（SKIP，不算失败）\n"
        print("\n" + out, end="", flush=True)
        record("步骤 4/8 数据库层验证", "SKIP", out)

    if args.minimal:
        skip_msg = "[run_all] --minimal 生效：跳过依赖浏览器/渲染的步骤（SKIP，不算失败）\n"
        print("\n" + skip_msg, end="", flush=True)
        record("步骤 5/8 渲染预览页", "SKIP", skip_msg)
        record("步骤 6/8 出图与 PNG 校验", "SKIP", skip_msg)
    else:
        run_opt("步骤 5/8：渲染 HTML 预览页（出图用）", "步骤 5/8 渲染预览页",
                [py, "scripts/render_html.py"])
        run_opt("步骤 6/8：无头浏览器出图并校验 PNG 结构", "步骤 6/8 出图与 PNG 校验",
                [py, "scripts/screenshot.py"])
    run_opt("步骤 7/8：生成逐条 AC 对照日志", "步骤 7/8 AC 对照日志",
            [py, "scripts/gen_ac_states.py"])

    hits, scanned, scan_mode = scan_forbidden()
    print("\n" + "=" * 78, flush=True)
    print("[run_all] 步骤 8/8：禁词扫描（扫描 %d 个文本文件；模式：%s）" % (scanned, scan_mode), flush=True)
    print("=" * 78, flush=True)
    if hits:
        for h in hits:
            print("  [HIT] " + h, flush=True)
        print("[run_all] -> FAIL（命中 %d 处；扫描 %d 个文件，模式：%s）" % (len(hits), scanned, scan_mode),
              flush=True)
        record("步骤 8/8 禁词扫描", "FAIL", "\n".join(hits))
    else:
        print("[run_all] 未命中任何禁词", flush=True)
        print("[run_all] -> PASS", flush=True)
        record("步骤 8/8 禁词扫描", "PASS",
               "未命中任何禁词（扫描 %d 个文本文件；模式：%s）" % (scanned, scan_mode))

    all_ok = all(status != "FAIL" for _n, status, _o in steps)

    print("\n" + "=" * 78, flush=True)
    print("[run_all] 汇总（共 %d 步）：" % len(steps), flush=True)
    for name, status, _out in steps:
        print("  %-28s %s" % (name, status), flush=True)
    print("[run_all] 总体：%s" % ("PASS" if all_ok else "FAIL"), flush=True)
    print("=" * 78, flush=True)

    # 把各步最新输出同步到 evidence/，保证证据与本次复跑同源（不再手工维护）
    _sync_evidence(py)

    if not args.no_log:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        log_path = CHECKS / ("run-all-%s.log" % stamp)
        with log_path.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write("# 一键复跑日志 clawhunt-2363-event-object-dictionary\n")
            fh.write("# UTC 时间：%s\n" % datetime.now(timezone.utc).isoformat())
            fh.write("# Python：%s\n" % sys.version.replace("\n", " "))
            for name, status, out in steps:
                fh.write("\n" + "#" * 78 + "\n")
                fh.write("# %s -> %s\n" % (name, status))
                fh.write("#" * 78 + "\n")
                fh.write(scrub_db_target(scrub_host_paths(out)))
                if not out.endswith("\n"):
                    fh.write("\n")
            fh.write("\n# 总体结果：%s\n" % ("PASS" if all_ok else "FAIL"))
        print("[run_all] 日志已写入 %s" % log_path.relative_to(ROOT).as_posix(), flush=True)
        # evidence/run-all.log 与本轮日志逐字同源，避免仓库里留着上一次复跑的旧证据
        (ROOT / "evidence" / "run-all.log").write_text(
            log_path.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        old_logs = sorted(CHECKS.glob("run-all-*.log"))
        for stale in old_logs[:-3]:
            try:
                stale.unlink()
                print("[run_all] 清理旧日志 %s" % stale.name, flush=True)
            except OSError:
                pass

    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
