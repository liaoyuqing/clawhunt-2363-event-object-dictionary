#!/usr/bin/env python3
"""用本机 Edge/Chrome 无头模式给 HTML 预览页出图（取证用）。

用法：
    python scripts/screenshot.py
    # 产物：docs/checks/preview-*.png

只用本机已安装的浏览器，不需要联网，不引用任何外部资源。

依赖：本机 Edge/Chrome（headless）+ Pillow（用于二次解码校验 PNG 像素）。
退出码约定（供 run_all 区分 SKIP 与 FAIL）：
  0 全部截图生成并通过结构 + Pillow 双重校验；
  1 有页面出图失败或校验不通过（真实失败）；
  2 依赖缺失（找不到浏览器或 Pillow 未安装）—— 显式 SKIP，绝不当成 PASS。
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import tempfile
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ROOT / "docs" / "checks"

PNG_MAGIC = bytes.fromhex("89504e470d0a1a0a")

# (页面文件, 截图文件, 窗口高度)
SHOTS = [
    ("preview.html", "preview-full.png", 2600),
    ("preview-enums.html", "preview-enums.png", 820),
    ("preview-computed.html", "preview-computed.png", 620),
    ("preview-fields.html", "preview-fields.png", 2600),
]

# 浏览器候选路径由环境变量拼装，不在本仓库里写死任何本机绝对路径。
BROWSER_SUBPATHS = [
    ("Microsoft", "Edge", "Application", "msedge.exe"),
    ("Google", "Chrome", "Application", "chrome.exe"),
]


def _from_registry() -> str:
    """从 Windows 注册表 App Paths 找浏览器（不依赖任何环境变量）。"""
    try:
        import winreg
    except ImportError:
        return ""
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for name in ("msedge.exe", "chrome.exe"):
            for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
                try:
                    with winreg.OpenKey(
                        hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\\" + name,
                        0, winreg.KEY_READ | view,
                    ) as key:
                        value, _kind = winreg.QueryValueEx(key, "")
                        if value and os.path.exists(value):
                            return value
                except OSError:
                    continue
    return ""


def _from_environment() -> str:
    """按环境变量拼出浏览器的常见安装位置。"""
    bases = []
    for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if base:
            bases.append(base)
    for base in bases:
        for parts in BROWSER_SUBPATHS:
            candidate = os.path.join(base, *parts)
            if os.path.exists(candidate):
                return candidate
    return ""


def find_browser() -> str:
    """按注册表 → 环境变量 → PATH 的顺序找浏览器。"""
    for finder in (_from_registry, _from_environment):
        found = finder()
        if found:
            return found
    for name in ("msedge", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def validate_png(path: Path) -> str:
    """校验 PNG 真实有效：魔数 + 块结构 + 像素行长度。返回描述。"""
    data = path.read_bytes()
    if data[:8] != PNG_MAGIC:
        raise ValueError("魔数不是 89504e47：" + data[:8].hex())
    off = 8
    idat = b""
    width = height = 0
    types = []
    while off + 8 <= len(data):
        length = struct.unpack(">I", data[off:off + 4])[0]
        ctype = data[off + 4:off + 8].decode("latin1", "replace")
        types.append(ctype)
        if ctype == "IDAT":
            idat += data[off + 8:off + 8 + length]
        if ctype == "IHDR":
            width = struct.unpack(">I", data[off + 8:off + 12])[0]
            height = struct.unpack(">I", data[off + 12:off + 16])[0]
        off += 12 + length
    raw = zlib.decompress(idat)
    expected = height * (1 + width * 3)
    if len(raw) != expected:
        raise ValueError("像素数据长度不符：%d != %d" % (len(raw), expected))
    return "PNG 有效（%dx%d，%d 字节，块=%s，魔数=89504e47）" % (
        width, height, len(data), ",".join(sorted(set(types))))


def pil_verify(path: Path) -> str:
    """用 Pillow 真正解码一次，确认像素可解、尺寸与结构一致（依赖缺失时抛 ImportError）。"""
    from PIL import Image  # 延迟导入，缺 Pillow 时由 main 统一转成 SKIP
    with Image.open(path) as im:
        im.load()
        w, h = im.size
        mode = im.mode
    return "Pillow 解码通过（%dx%d，mode=%s）" % (w, h, mode)


def shoot(browser: str, page: str, out_name: str, height: int, profile: str) -> str:
    target = CHECKS / out_name
    if target.exists():
        target.unlink()
    url = "file:///" + (CHECKS / page).as_posix()
    argv = [
        browser, "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
        "--user-data-dir=" + profile, "--virtual-time-budget=5000",
        "--force-device-scale-factor=1",
        "--window-size=1600,%d" % height,
        "--screenshot=" + str(target),
        url,
    ]
    subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=180, check=False)
    for _ in range(60):
        if target.exists() and target.stat().st_size > 1000:
            struct_desc = validate_png(target)
            pil_desc = pil_verify(target)
            return struct_desc + "；" + pil_desc
        time.sleep(0.4)
    raise RuntimeError("截图未生成：" + out_name)


def main() -> int:
    CHECKS.mkdir(parents=True, exist_ok=True)
    # 依赖 1：Pillow（用于把生成的 PNG 真正解码一次）
    try:
        import PIL  # noqa: F401
    except ImportError:
        print("[screenshot] WARN 未安装 Pillow，无法解图校验 —— 本步 SKIP（退出码 2，不算通过）")
        return 2
    # 依赖 2：本机 Edge/Chrome
    browser = find_browser()
    if not browser:
        print("[screenshot] WARN 未找到本机 Edge/Chrome headless —— 本步 SKIP（退出码 2，不算通过）")
        return 2
    print("[screenshot] 使用浏览器：" + Path(browser).name)
    failed = []
    for page, out_name, height in SHOTS:
        if not (CHECKS / page).exists():
            failed.append("%s 缺页面文件 %s" % (out_name, page))
            continue
        profile = tempfile.mkdtemp(prefix="dsh-shot-")
        try:
            desc = shoot(browser, page, out_name, height, profile)
            print("[screenshot] %s -> %s" % (out_name, desc))
        except Exception as exc:  # noqa: BLE001
            failed.append("%s：%s" % (out_name, exc))
            print("[screenshot] %s 失败：%s" % (out_name, exc))
        finally:
            shutil.rmtree(profile, ignore_errors=True)
    if failed:
        print("[screenshot] 失败项：")
        for f in failed:
            print("  - " + f)
        return 1
    print("[screenshot] 全部截图完成并通过 PNG 结构校验")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
