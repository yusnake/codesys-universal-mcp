#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通用多品牌 CODESYS IDE 交互式启动器（支持拖入 .project，自动处理 WinError 740 提权）。"""

import subprocess
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

BASE_DIR = Path(__file__).resolve().parent
WATCHER = BASE_DIR / "watcher.py"
sys.path.insert(0, str(BASE_DIR))

from ide_discovery import build_launch_command, discover_codesys_ides  # noqa: E402


def main() -> None:
    proj = sys.argv[1].strip('"') if len(sys.argv) > 1 else ""
    ides = discover_codesys_ides()
    if not ides:
        print("[错误] 本机未探测到任何 CODESYS / OEM IDE。请手动设置环境变量 CODESYS_EXE。")
        input("按回车退出...")
        return

    print("===================================================================")
    print("  通用 CODESYS MCP 模式启动器 (支持原版 / 雷赛 / 汇川 / 台达等)")
    print("===================================================================")
    if proj:
        print(f"  目标工程：{proj}\n")

    if len(ides) == 1:
        chosen = ides[0]
    else:
        for idx, item in enumerate(ides, 1):
            prof = f" | Profile: {item['default_profile']}" if item["default_profile"] else ""
            ver = f" [{item['version_hint']}]" if item["version_hint"] else ""
            print(f"  [{idx}] {item['vendor']} - {item['name']}{ver} ({item['arch']}){prof}")
            print(f"      {item['exe_path']}")
        print()
        sel = input(f"请选择要启动的 IDE 编号 (默认 1): ").strip()
        try:
            i = int(sel) - 1 if sel else 0
            chosen = ides[i]
        except Exception:
            chosen = ides[0]

    cmd = build_launch_command(
        exe_path=chosen["exe_path"],
        watcher_script=str(WATCHER),
        profile=chosen["default_profile"],
        project_path=proj,
        no_ui=False,
    )
    print(f"\n正在启动：{chosen['vendor']} ({chosen['name']})")
    print(f"命令行：{cmd}\n")

    try:
        subprocess.Popen(cmd, shell=False)
        print("已拉起！软件打开后界面完全不锁定，AI MCP 将自动无缝接通。")
    except OSError as exc:
        if getattr(exc, "winerror", None) == 740:
            print("检测到该 IDE 需要管理员权限，正在触发 UAC 提权启动...")
            args_only = cmd[len(f'"{chosen["exe_path"]}"'):].strip()
            ps = [
                "powershell",
                "-NoProfile",
                "-Command",
                f"Start-Process -FilePath '{chosen['exe_path']}' -ArgumentList '{args_only.replace(chr(39), chr(39)*2)}' -Verb RunAs",
            ]
            subprocess.Popen(ps, shell=False)
            print("请在弹出的 UAC 窗口中点击【是】。")
        else:
            print(f"[启动失败] {exc}")
            input("按回车退出...")


if __name__ == "__main__":
    main()
