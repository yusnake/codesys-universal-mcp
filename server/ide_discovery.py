#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
多厂商 / 多版本 CODESYS V3.5 及 OEM IDE 自动发现模块
支持：
  - 原版 CODESYS V3.5 (SP11 ~ SP22+, 32/64位)
  - 雷赛 LeadSys Studio / 汇川 InoProShop / 台达 DIAStudio / 禾川 / 固高 /
    施耐德 Machine Expert / WAGO e!COCKPIT / 博世 Rexroth / 易福门 / 魏德米勒等所有基于 CODESYS ScriptEngine 的 IDE
"""

import os
import re
from pathlib import Path

# 已知 CODESYS 及主流 OEM 主程序可执行文件识别特征（小写）
IDE_EXE_PATTERNS = [
    ("CODESYS", "codesys.exe"),
    ("LeadSys Studio (雷赛)", "leadsys studio.exe"),
    ("InoProShop (汇川)", "inoproshop.exe"),
    ("HCPWorks3 (禾川)", "hcpworks"),
    ("HCFA (禾川)", "hcfa"),
    ("DIADesigner-AX (台达)", "diadesigner"),
    ("DIAStudio (台达)", "diastudio.exe"),
    ("Machine Expert (施耐德)", "machineexpert.exe"),
    ("SoMachine (施耐德)", "somachine.exe"),
    ("e!COCKPIT (WAGO)", "ecockpit.exe"),
    ("ctrlX PLC Engineering (博世)", "ctrlx"),
    ("Automation Builder (ABB)", "automationbuilder.exe"),
]

# 明确排除的辅助工具 exe（位于 Common 目录下但不是主 IDE）
EXCLUDE_EXE_KEYWORDS = (
    "installer",
    "uninst",
    "package",
    "ipmcli",
    "lacutil",
    "reptool",
    "repair",
    "deleteplugin",
    "dependencies",
    "html5",
    "importlibrary",
    "visualstyles",
    "onlinehelp",
    "accessdatabase",
    "filehandle",
    "studiotool",
    "gateway",
    "iecfile",
    "setup",
    "updater",
    "crash",
)


def _guess_vendor_and_name(exe_path: Path) -> tuple[str, str]:
    lname = exe_path.name.lower()
    full_l = str(exe_path).lower()
    for label, pat in IDE_EXE_PATTERNS:
        if lname == pat or (pat in lname and len(pat) > 4):
            return label, exe_path.stem
    if "leadshine" in full_l or "leadsys" in full_l:
        return "LeadSys Studio (雷赛)", exe_path.stem
    if "inovance" in full_l or "inopro" in full_l:
        return "InoProShop (汇川)", exe_path.stem
    if "delta" in full_l:
        return "Delta (台达)", exe_path.stem
    if "schneider" in full_l:
        return "Schneider (施耐德)", exe_path.stem
    if "wago" in full_l:
        return "WAGO", exe_path.stem
    if "codesys" in full_l:
        return "CODESYS", exe_path.stem
    return "CODESYS OEM", exe_path.stem


def _is_codesys_common_dir(common_dir: Path) -> bool:
    """判断一个 Common 目录是否确为 CODESYS V3.5 内核目录（存在核心特征文件）。"""
    markers = (
        "CoreInstallerSupport.exe",
        "PackageManager.exe",
        "IPMCLI.exe",
        "Core.dll",
        "ComponentModel.dll",
    )
    for m in markers:
        if (common_dir / m).exists():
            return True
    parent_plugins = common_dir.parent / "PlugIns"
    if parent_plugins.is_dir():
        return True
    return False


def _find_profiles(common_dir: Path) -> list[str]:
    profiles_dir = common_dir.parent / "Profiles"
    if not profiles_dir.is_dir():
        return []
    found = sorted(
        [p.stem for p in profiles_dir.glob("*.profile") if p.is_file()],
        reverse=True,
    )
    return found


def _extract_version_hint(exe_path: Path, profiles: list[str]) -> str:
    text = str(exe_path) + " " + " ".join(profiles)
    m = re.search(r"(3\.5\.\d+(?:\.\d+)?|V3\.5\s*SP\d+(?:\s*Patch\s*\d+)?)", text, re.IGNORECASE)
    return m.group(1) if m else ""


def _pick_main_ide_exe(common_dir: Path) -> list[Path]:
    exes: list[Path] = []
    try:
        candidates = sorted(common_dir.glob("*.exe"))
    except OSError:
        return []

    for exe in candidates:
        lname = exe.name.lower()
        if any(ex in lname for ex in EXCLUDE_EXE_KEYWORDS):
            continue
        # 优先匹配已知主 IDE 命名
        matched_known = any(lname == pat or (len(pat) > 4 and pat in lname) for _, pat in IDE_EXE_PATTERNS)
        if matched_known:
            exes.append(exe)
            continue
        # 兜底：若目录下有同名 .exe.config 且为标准 .NET 主程序
        if (common_dir / (exe.name + ".config")).exists():
            if any(k in lname for k in ("codesys", "studio", "shop", "expert", "designer", "engineering", "plc", "work", "ide")):
                exes.append(exe)
    return exes


def discover_codesys_ides(extra_paths: list[str] | None = None) -> list[dict]:
    """扫描本机所有已安装的 CODESYS V3.5 及 OEM IDE，返回结构化列表。"""
    results: list[dict] = []
    seen_exes: set[str] = set()

    def register_exe(exe: Path, source: str, forced_profile: str = "") -> None:
        try:
            resolved = str(exe.resolve())
        except OSError:
            resolved = str(exe)
        norm = os.path.normcase(resolved)
        if norm in seen_exes or not exe.is_file():
            return
        seen_exes.add(norm)
        common_dir = exe.parent
        profiles = _find_profiles(common_dir)
        default_profile = forced_profile or (profiles[0] if profiles else "")
        vendor, stem = _guess_vendor_and_name(exe)
        arch = "x86" if "program files (x86)" in norm else "x64"
        results.append({
            "id": f"{stem}_{len(results) + 1}",
            "vendor": vendor,
            "name": stem,
            "exe_path": resolved,
            "profiles": profiles,
            "default_profile": default_profile,
            "version_hint": _extract_version_hint(exe, profiles),
            "arch": arch,
            "source": source,
        })

    # 1. 优先读取环境变量显式指定的 IDE（最高优先级）
    env_exe = os.environ.get("CODESYS_EXE") or os.environ.get("LEADSYS_EXE") or ""
    env_prof = os.environ.get("CODESYS_PROFILE") or os.environ.get("LEADSYS_PROFILE") or ""
    if env_exe and Path(env_exe).is_file():
        register_exe(Path(env_exe), "env", forced_profile=env_prof)

    # 2. 扫描额外传入的路径
    for ep in extra_paths or []:
        p = Path(ep)
        if p.is_file() and p.suffix.lower() == ".exe":
            register_exe(p, "custom")

    # 3. 扫描标准安装根目录（深度 <= 3 层寻找 Common 目录，速度快且覆盖全品牌 OEM）
    scan_roots = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
    ]
    # 也顺带检查常见自定义盘根目录（如 D:\CODESYS, D:\LeadShineControl 等）
    for drv in ("D:\\", "E:\\"):
        if os.path.exists(drv):
            scan_roots.append(Path(drv))

    for root in scan_roots:
        if not root.is_dir():
            continue
        try:
            top_dirs = list(root.iterdir())
        except OSError:
            continue
        for d1 in top_dirs:
            if not d1.is_dir():
                continue
            # 快速初筛，避免遍历无关大型软件目录
            d1_l = d1.name.lower()
            interesting = any(
                kw in d1_l
                for kw in (
                    "codesys", "3s", "lead", "inovance", "inopro", "hcfa", "hcpworks", "delta",
                    "schneider", "wago", "beckhoff", "bosch", "rexroth", "weidmuller",
                    "ifm", "eaton", "keba", "abb", "googol", "autoware", "xinje", "plc",
                )
            )
            if not interesting:
                continue

            # 递归查找 Common 目录（最多深入 4 层，跳过无关大目录以保证毫秒级扫描）
            candidate_commons: list[Path] = []
            skip_dirs = {
                "plugins", "profiles", "packages", "onlinehelp", "documentation",
                "docscripting", "gatewayplc", "driver", "drivers", "burn", "library",
                "libraries", "templates", "samples", "common32", "launcher",
            }

            def _scan_common(cur: Path, depth: int) -> None:
                if depth > 4:
                    return
                try:
                    children = list(cur.iterdir())
                except OSError:
                    return
                for sub in children:
                    if not sub.is_dir():
                        continue
                    sl = sub.name.lower()
                    if sl == "common":
                        candidate_commons.append(sub)
                    elif sl not in skip_dirs and depth < 4:
                        _scan_common(sub, depth + 1)

            _scan_common(d1, 1)

            for cdir in candidate_commons:
                if _is_codesys_common_dir(cdir):
                    for exe in _pick_main_ide_exe(cdir):
                        register_exe(exe, "scan")

    return results


def build_launch_command(exe_path: str, watcher_script: str, profile: str = "", project_path: str = "", no_ui: bool = False) -> str:
    """
    构造严格符合 CODESYS 命令行解析规则的启动字符串：
    注意：CODESYS 要求等号后单独加双引号（如 --profile="..."），
    不能把整个参数包在一对双引号里，因此返回原始命令行字符串供 Popen(..., shell=False) 使用。
    """
    parts = [f'"{exe_path}"']
    if profile:
        parts.append(f'--profile="{profile}"')
    if project_path:
        parts.append(f'--project="{project_path}"')
    if no_ui:
        parts.append("--noUI")
    if watcher_script:
        parts.append(f'--runscript="{watcher_script}"')
    return " ".join(parts)


if __name__ == "__main__":
    import json
    import sys
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ides = discover_codesys_ides()
    print(json.dumps(ides, ensure_ascii=False, indent=2))
