#!/usr/bin/env python3
"""一键复跑入口：跑完整条验证链，并把全部输出落到 docs/checks/。

用法：
    python scripts/run_all.py            # 复跑并写日志
    python scripts/run_all.py --no-log   # 只跑，不写日志文件

链路（任何一步失败即整体失败，退出码非 0）：
  1. 单元测试（pytest）                 —— AC1 / AC2 / AC3 的逐条用例
  2. 导出物生成与一致性校验（gen_all）  —— 字典与文档/JSON/SQL 同源
  3. PostgreSQL 16 数据库层验证（可选）  —— AC2 的数据库层强制点
  4. 汇总核对（AC 覆盖 + 禁词扫描）     —— 交付前的自检

第 3 步需要环境变量 PG16_URL；未设置则跳过（不算失败），输出里会写明已跳过。
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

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
    return ok, proc.stdout


def scan_forbidden() -> tuple:
    """扫描仓库内文本文件里的禁词，返回 (命中列表, 扫描文件数)。"""
    hits = []
    scanned = 0
    skip_dirs = {".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules"}
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in skip_dirs for part in path.parts):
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
                rel = path.relative_to(ROOT).as_posix()
                hits.append("%s [%s] line %d" % (rel, label, text[:m.start()].count("\n") + 1))
    return hits, scanned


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
        ("screenshot.log", [py, "scripts/screenshot.py"]),
        ("ac-states.log", [py, "scripts/gen_ac_states.py"]),
    ]
    for name, argv in jobs:
        (ev / name).write_text(scrub_host_paths(_capture(argv, env)), encoding="utf-8")
    if env.get("PG16_URL"):
        (ev / "pg16-verify.log").write_text(
            scrub_host_paths(_capture([py, "scripts/pg16_verify.py"], env)), encoding="utf-8")
    print("[run_all] evidence/ 已同步 %d 份日志" % (len(jobs) + (1 if env.get("PG16_URL") else 0)),
          flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="一键复跑：测试 + 导出物 + 数据库层验证 + 自检")
    ap.add_argument("--no-log", action="store_true", help="不写日志文件")
    args = ap.parse_args()

    CHECKS.mkdir(parents=True, exist_ok=True)
    py = sys.executable
    steps = []
    all_ok = True

    ok, out = run_step("步骤 1/5：单元测试（AC1 / AC2 / AC3 逐条用例）", [py, "-m", "pytest", "-v", "--tb=short"])
    steps.append(("步骤 1/5 单元测试", ok, out))
    all_ok = all_ok and ok

    ok, out = run_step("步骤 2/5：生成导出物（字典 → JSON/CSV/MD/SQL）", [py, "scripts/gen_all.py"])
    steps.append(("步骤 2/5 生成导出物", ok, out))
    all_ok = all_ok and ok

    ok, out = run_step("步骤 2b/5：校验导出物与字典一致", [py, "scripts/gen_all.py", "--check"])
    steps.append(("步骤 2b/5 导出物一致性", ok, out))
    all_ok = all_ok and ok

    env = dict(os.environ)
    if env.get("PG16_URL"):
        ok, out = run_step("步骤 3/5：PostgreSQL 16 数据库层验证（AC2 强制点）",
                           [py, "scripts/pg16_verify.py"], env=env)
    else:
        out = "[run_all] 未设置 PG16_URL，跳过数据库层验证（不算失败）\n"
        print("\n" + out, end="", flush=True)
        ok = True
    steps.append(("步骤 3/5 数据库层验证", ok, out))
    all_ok = all_ok and ok

    ok, out = run_step("步骤 3b/5：渲染 HTML 预览页（出图用）", [py, "scripts/render_html.py"])
    steps.append(("步骤 3b/5 渲染预览页", ok, out))
    all_ok = all_ok and ok

    ok, out = run_step("步骤 3c/5：无头浏览器出图并校验 PNG 结构", [py, "scripts/screenshot.py"])
    steps.append(("步骤 3c/5 出图与 PNG 校验", ok, out))
    all_ok = all_ok and ok

    ok, out = run_step("步骤 3d/5：生成逐条 AC 对照日志", [py, "scripts/gen_ac_states.py"])
    steps.append(("步骤 3d/5 AC 对照日志", ok, out))
    all_ok = all_ok and ok

    hits, scanned = scan_forbidden()
    print("\n" + "=" * 78, flush=True)
    print("[run_all] 步骤 4/5：禁词扫描（扫描 %d 个文本文件）" % scanned, flush=True)
    print("=" * 78, flush=True)
    if hits:
        for h in hits:
            print("  [HIT] " + h, flush=True)
        print("[run_all] -> FAIL（命中 %d 处）" % len(hits), flush=True)
        steps.append(("步骤 4/5 禁词扫描", False, "\n".join(hits)))
        all_ok = False
    else:
        print("[run_all] 未命中任何禁词", flush=True)
        print("[run_all] -> PASS", flush=True)
        steps.append(("步骤 4/5 禁词扫描", True, "未命中任何禁词（扫描 %d 个文本文件）" % scanned))

    print("\n" + "=" * 78, flush=True)
    print("[run_all] 汇总：", flush=True)
    for name, ok, _out in steps:
        print("  %-28s %s" % (name, "PASS" if ok else "FAIL"), flush=True)
    print("[run_all] 总体：%s" % ("PASS" if all_ok else "FAIL"), flush=True)
    print("=" * 78, flush=True)

    # 把各步最新输出同步到 evidence/，保证证据与本次复跑同源（不再手工维护）
    _sync_evidence(py)

    if not args.no_log:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        log_path = CHECKS / ("run-all-%s.log" % stamp)
        with log_path.open("w", encoding="utf-8") as fh:
            fh.write("# 一键复跑日志 clawhunt-2363-event-object-dictionary\n")
            fh.write("# UTC 时间：%s\n" % datetime.now(timezone.utc).isoformat())
            fh.write("# Python：%s\n" % sys.version.replace("\n", " "))
            for name, ok, out in steps:
                fh.write("\n" + "#" * 78 + "\n")
                fh.write("# %s -> %s\n" % (name, "PASS" if ok else "FAIL"))
                fh.write("#" * 78 + "\n")
                fh.write(scrub_host_paths(out))
                if not out.endswith("\n"):
                    fh.write("\n")
            fh.write("\n# 总体结果：%s\n" % ("PASS" if all_ok else "FAIL"))
        print("[run_all] 日志已写入 %s" % log_path.relative_to(ROOT).as_posix(), flush=True)
        # 只保留最近 3 份复跑日志，避免仓库里堆积历史日志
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
