#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
通用 CODESYS V3.5 / OEM 本地 MCP Server（零第三方依赖，纯 Python 3 标准库实现）
适用范围：
  原版 CODESYS V3.5 (SP11~SP22+) 及雷赛 LeadSys Studio、汇川 InoProShop、台达 DIAStudio、
  禾川、施耐德 Machine Expert、WAGO e!COCKPIT 等全部基于 CODESYS ScriptEngine 的 IDE。

核心能力（共 30 个纯离线工程工具）：
  - IDE 发现与工程生命周期：list_ides / status / start_ide / open / save / close
  - 代码树、读写、局部精准替换（带 Diff）、新建、删除、重命名/移动、XML 导入导出
  - 社区最佳实践双向 .st 镜像同步与红绿 Git Diff 工作流：sync_pull / sync_push / diff
  - 社区高阶离线诊断与配置：
    · Task 任务调度管理
    · 硬件设备树、设备库检索、从站/伺服轴增删改与设备/轴参数直读直写、IO 映射读写
    · 库仓库检索、工程库增删与占位符版本重定向、后台零干扰库接口与符号文档提取
    · 全工程变量交叉引用搜索
  - 原生编译（增量/清理重编）返回结构化 Error/Warning

严格安全红线：
  不包含任何在线登录、下载程序、变量强置或启停 PLC 的接口；设备运行与真机安全完全由工程师人工把控。
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

SERVER_DIR = Path(__file__).resolve().parent
WATCHER_SCRIPT = SERVER_DIR / "watcher.py"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from codesys_sync import (  # noqa: E402
    get_ipc_dirs,
    get_mirror_diff,
    pull_from_ide,
    push_to_ide,
    read_heartbeat,
    remove_single_from_mirror,
    send_ipc,
    sync_single_to_mirror,
)
from ide_discovery import build_launch_command, discover_codesys_ides  # noqa: E402


def log_err(msg: str) -> None:
    sys.stderr.write(f"[codesys-mcp] {msg}\n")
    sys.stderr.flush()


def _select_ide(ide_query: str = "", exe_path: str = "", profile: str = "") -> tuple[str, str, str]:
    """根据用户指定或自动探测选出 (exe_path, profile, ide_label)。"""
    if exe_path and Path(exe_path).is_file():
        ides = discover_codesys_ides(extra_paths=[exe_path])
        matched = next((x for x in ides if os.path.normcase(x["exe_path"]) == os.path.normcase(str(Path(exe_path).resolve()))), None)
        prof = profile or (matched["default_profile"] if matched else "")
        return str(Path(exe_path).resolve()), prof, (matched["vendor"] if matched else Path(exe_path).stem)

    ides = discover_codesys_ides()
    if not ides:
        return "", "", ""

    q = (ide_query or "").strip().lower()
    if q:
        for item in ides:
            hay = " ".join([item["id"], item["vendor"], item["name"], item["exe_path"], item["version_hint"], item["default_profile"]]).lower()
            if q in hay:
                return item["exe_path"], profile or item["default_profile"], f"{item['vendor']} ({item['name']})"
        return "", "", ""

    first = ides[0]
    return first["exe_path"], profile or first["default_profile"], f"{first['vendor']} ({first['name']})"


def start_codesys_ide(
    ide_query: str = "",
    exe_path: str = "",
    profile: str = "",
    project_path: str = "",
    wait_seconds: float = 45.0,
) -> dict:
    if not WATCHER_SCRIPT.exists():
        return {"ok": False, "error": f"未找到 watcher.py：{WATCHER_SCRIPT}"}

    hb = read_heartbeat()
    if hb and hb.get("alive"):
        if project_path and os.path.normcase(hb.get("project_path", "")) != os.path.normcase(project_path):
            return send_ipc("open_project", {"path": project_path}, timeout=60.0, handle_ok_dialogs=True)
        return {"ok": True, "message": "CODESYS MCP Watcher 已在线运行", "status": hb}

    chosen_exe, chosen_prof, label = _select_ide(ide_query=ide_query, exe_path=exe_path, profile=profile)
    if not chosen_exe:
        avail = discover_codesys_ides()
        return {
            "ok": False,
            "error": "未匹配到可用的 CODESYS / OEM IDE，请检查 exe_path 或先调用 codesys_list_ides 查看本机已安装的 IDE。",
            "available_ides": avail,
        }

    _, _, hb_file = get_ipc_dirs()
    try:
        if hb_file.exists():
            hb_file.unlink()
    except OSError:
        pass

    # 先拉起空 IDE 挂载 Watcher，待心跳就绪后再通过 open_project 静默打开工程，避免启动期缺库弹窗阻塞
    cmd = build_launch_command(
        exe_path=chosen_exe,
        watcher_script=str(WATCHER_SCRIPT),
        profile=chosen_prof,
        project_path="",
        no_ui=False,
    )
    log_err(f"Launching {label}: {cmd}")
    try:
        subprocess.Popen(cmd, shell=False)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 740:
            return {
                "ok": False,
                "error": (
                    f"目标 IDE ({chosen_exe}) 设置了需要管理员权限启动 (WinError 740)。"
                    "请手动正常启动该 IDE 后，点击菜单【工具 -> 脚本 -> 执行脚本】选中 watcher.py，"
                    "或右键以管理员身份运行【启动CODESYS_MCP模式.bat】。"
                ),
                "watcher_script": str(WATCHER_SCRIPT),
                "launch_command": cmd,
            }
        return {"ok": False, "error": f"启动 IDE 失败：{exc}", "launch_command": cmd}

    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        hb = read_heartbeat()
        if hb and hb.get("alive"):
            if project_path:
                open_res = send_ipc("open_project", {"path": project_path}, timeout=60.0, handle_ok_dialogs=True)
                if not open_res.get("ok"):
                    return open_res
                return {
                    "ok": True,
                    "message": f"{label} 已启动并打开工程",
                    "status": read_heartbeat() or hb,
                    "open_result": open_res,
                }
            return {"ok": True, "message": f"{label} 已启动且 Watcher 连接成功", "status": hb}
        time.sleep(0.5)

    return {
        "ok": False,
        "error": f"已拉起 {label}，但 {wait_seconds}s 内未检测到 Watcher 心跳。请检查窗口是否弹出提示框，或在菜单执行 watcher.py。",
        "watcher_script": str(WATCHER_SCRIPT),
    }


def _auto_mirror_after_mutation(tool_name: str, res: dict) -> None:
    """写/替/建/删/改名成功后，若工程同级存在 src_mirror/，自动保持镜像文件同步。"""
    try:
        hb = read_heartbeat()
        proj_path = (hb or {}).get("project_path", "")
        if not proj_path:
            return
        mirror_dir = Path(proj_path).parent / "src_mirror"
        if not mirror_dir.exists():
            return

        if tool_name == "codesys_delete_object":
            remove_single_from_mirror(mirror_dir, res.get("deleted_path", ""))
            return

        if tool_name == "codesys_rename_object":
            old_p = res.get("old_path", "")
            new_p = res.get("new_path", "")
            if old_p:
                remove_single_from_mirror(mirror_dir, old_p)
            if new_p:
                rd = send_ipc("read_object", {"target": new_p}, timeout=10.0)
                if rd.get("ok"):
                    sync_single_to_mirror(mirror_dir, rd)
            return

        obj_path = res.get("path", "")
        if not obj_path or res.get("type") == "Folder":
            return
        rd = send_ipc("read_object", {"target": obj_path}, timeout=10.0)
        if rd.get("ok"):
            sync_single_to_mirror(mirror_dir, rd)
    except Exception as exc:
        log_err(f"auto mirror sync skipped: {exc}")


# =========================================================================================
# 30 个全通用离线 CODESYS MCP 工具定义
# =========================================================================================
TOOLS = [
    {
        "name": "codesys_list_ides",
        "description": "自动扫描本机已安装的所有 CODESYS V3.5 及 OEM IDE（原版 CODESYS、雷赛 LeadSys、汇川 InoProShop、台达、禾川、施耐德等）及其 exe 路径和可用 profile。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "codesys_status",
        "description": "检查当前已连接的 CODESYS/OEM IDE 状态（宿主 IDE 名称、PID、Python 版本、打开的 .project 路径、未保存状态、活跃 Application、镜像目录状态）。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "codesys_start_ide",
        "description": "启动本机指定的 CODESYS 或 OEM IDE（可见窗口）并自动挂载常驻 Watcher；若已有实例在线则直接复用或打开指定工程。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ide_query": {"type": "string", "description": "可选，模糊匹配 IDE 名称/厂商/版本（如 'CODESYS'、'LeadSys'、'3.5.21'、'InoProShop'）。"},
                "exe_path": {"type": "string", "description": "可选，直接指定 IDE 可执行文件绝对路径。"},
                "profile": {"type": "string", "description": "可选，显式指定 --profile 名称（留空则自动匹配）。"},
                "project_path": {"type": "string", "description": "可选，启动时直接打开的 .project 绝对路径。"},
                "wait_seconds": {"type": "number", "description": "等待就绪超时秒数，默认 45。"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_open_project",
        "description": "在当前已连接的 CODESYS/OEM IDE 中静默打开指定的 .project 工程文件。",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": ".project 文件绝对路径。"}},
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_save_project",
        "description": "保存当前打开的工程（可选提供 save_as_path 执行另存为备份）。",
        "inputSchema": {
            "type": "object",
            "properties": {"save_as_path": {"type": "string", "description": "可选，另存为目标 .project 绝对路径。"}},
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_close_project",
        "description": "关闭当前打开的工程（不退出 IDE 窗口）。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "codesys_get_tree",
        "description": "获取当前工程对象树（Folder/POU/Action/Method/Property/GVL/DUT/Task/Device 等名称、路径与类型）。",
        "inputSchema": {
            "type": "object",
            "properties": {"root_path": {"type": "string", "description": "可选，指定子树起点（默认活跃 Application；传 '/' 或 'Device' 可查整棵工程/硬件树）。"}},
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_read_object",
        "description": "读取指定 POU、Action、Method、Property、GVL、DUT 或 PersistentVars 的完整声明区和 ST 实现区。",
        "inputSchema": {
            "type": "object",
            "properties": {"target": {"type": "string", "description": "对象名或相对路径（如 'PRG_AutoMain/A04_自动流程' 或 'GVL_IO'）。"}},
            "required": ["target"],
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_write_object",
        "description": "修改指定对象的声明区和/或实现区（原地保留 GUID 与任务/硬件绑定），自动返回标准 Unified Diff 并同步更新本地 src_mirror。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "对象名或路径。"},
                "declaration": {"type": "string", "description": "可选，新的声明区完整文本。"},
                "implementation": {"type": "string", "description": "可选，新的 ST 实现区完整文本。"},
            },
            "required": ["target"],
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_replace_text",
        "description": "对指定对象执行局部精确字符串替换（修改大块代码无需整篇覆写），返回替换次数与标准 Unified Diff 并同步本地 src_mirror。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "对象名或路径。"},
                "old_text": {"type": "string", "description": "要查找替换的原始精确文本片段。"},
                "new_text": {"type": "string", "description": "替换后的新文本片段。"},
                "section": {"type": "string", "enum": ["both", "declaration", "implementation"], "description": "替换范围，默认 both。"},
                "replace_all": {"type": "boolean", "description": "是否替换全部匹配项，默认 false（仅替换第一处）。"},
            },
            "required": ["target", "old_text", "new_text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_create_object",
        "description": "新建 Folder、GVL、DUT、POU（Program/FunctionBlock/Function）、Action、Method 或 Property，可直接写入初始代码并同步镜像。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "parent": {"type": "string", "description": "父节点名称或路径（空为 Application 根；建 Action/Method/Property 填所属 POU）。"},
                "name": {"type": "string", "description": "新对象名称。"},
                "kind": {"type": "string", "enum": ["Folder", "GVL", "DUT", "POU", "Action", "Method", "Property"]},
                "pou_type": {"type": "string", "enum": ["Program", "FunctionBlock", "Function"]},
                "dut_type": {"type": "string", "enum": ["Structure", "Enumeration", "Alias", "Union"]},
                "return_type": {"type": "string", "description": "Function/Method/Property 的返回类型（如 'BOOL'、'REAL'）。"},
                "declaration": {"type": "string"},
                "implementation": {"type": "string"},
            },
            "required": ["name", "kind"],
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_delete_object",
        "description": "从工程中删除指定对象（POU/Action/Method/Property/GVL/DUT/Folder）并同步移除镜像文件。",
        "inputSchema": {
            "type": "object",
            "properties": {"target": {"type": "string", "description": "要删除的对象名称或路径。"}},
            "required": ["target"],
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_rename_object",
        "description": "重命名对象或将其移动到其他父文件夹下，并同步更新镜像目录。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "源对象名称或路径。"},
                "new_name": {"type": "string", "description": "可选，新对象名称。"},
                "new_parent": {"type": "string", "description": "可选，新父节点路径（传 '/' 移到 Application 根）。"},
            },
            "required": ["target"],
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_import_xml",
        "description": "导入 PLCopenXML (.xml) 到工程（保留文件夹结构）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "xml_path": {"type": "string", "description": "PLCopenXML 绝对路径。"},
                "target_parent": {"type": "string", "description": "可选，目标父节点路径。"},
            },
            "required": ["xml_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_export_xml",
        "description": "将指定对象或整个 Application 导出为标准 PLCopenXML (.xml)。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "xml_path": {"type": "string", "description": "目标 .xml 绝对路径。"},
                "target": {"type": "string", "description": "可选，导出对象路径（留空导出活跃 Application）。"},
                "recursive": {"type": "boolean", "description": "是否递归包含子对象，默认 true。"},
            },
            "required": ["xml_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_sync_pull",
        "description": "【双向 Diff 核心】从当前打开的 CODESYS 工程全量高速拉取所有文本对象到工程同级 src_mirror/*.st，自动维护本地 Git 仓库并返回改动状态（可捕获工程师在 IDE 内手改的代码）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mirror_dir": {"type": "string", "description": "可选，自定义镜像目录路径（默认 <工程目录>/src_mirror）。"},
                "commit_message": {"type": "string", "description": "可选，拉取完成后顺手创建一个 Git 快照提交。"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_sync_push",
        "description": "【双向 Diff 核心】将本地 src_mirror/*.st 中修改或新增的文件增量推回当前打开的 CODESYS 工程（配合先编辑 .st 看原生红绿 Diff，再一键推送+编译）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mirror_dir": {"type": "string", "description": "可选，自定义镜像目录。"},
                "target": {"type": "string", "description": "可选，仅推送单个对象路径（留空则自动增量推送所有有变动的文件）。"},
                "allow_delete": {"type": "boolean", "description": "是否同步删除本地已删掉的工程对象，默认 false（防误删）。"},
                "auto_build": {"type": "boolean", "description": "推送完成后是否立即执行原生编译，默认 false。"},
                "auto_save": {"type": "boolean", "description": "推送完成后是否立即保存 .project，默认 false。"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_diff",
        "description": "查看 src_mirror 的 Git 改动状态（M/A/D）和逐行 Unified Diff；可选先从 CODESYS 拉取最新代码再对比。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mirror_dir": {"type": "string", "description": "可选，自定义镜像目录。"},
                "pull_first": {"type": "boolean", "description": "是否先从 IDE 拉取最新代码再对比，默认 false。"},
                "target": {"type": "string", "description": "可选，仅看指定对象的 Diff。"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_list_tasks",
        "description": "读取 Task Configuration 下所有任务的名称、类型（Cyclic/Freewheeling 等）、周期、优先级及已绑定的 POU 调用列表。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "codesys_manage_task_calls",
        "description": "直接向指定任务添加（add）、移除（remove）或替换（replace）POU 调用，无需手动去 Task Configuration 点选。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_name": {"type": "string", "description": "目标任务名（如 'MainTask'、'EtherCAT_Task'）。"},
                "operation": {"type": "string", "enum": ["add", "remove", "replace"]},
                "pou_name": {"type": "string", "description": "目标 POU 名称。"},
                "new_pou_name": {"type": "string", "description": "仅 operation='replace' 时必填的新 POU 名称。"},
                "index": {"type": "integer", "description": "可选，operation='add' 时的插入位置索引（0 表示最前）。"},
            },
            "required": ["task_name", "operation", "pou_name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_get_devices_io",
        "description": "读取整个硬件设备树（Device、EtherCAT 主站/从站、SoftMotion 伺服轴、本体与扩展 IO 模块）及各通道当前绑定的 IO 变量映射。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_name": {"type": "string", "description": "可选，仅查询指定单个设备节点（如 'High_Speed_IO_Module'）。"},
                "include_empty": {"type": "boolean", "description": "是否包含未绑定变量的空通道，默认 true。"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_set_io_mapping",
        "description": "直接将工程变量绑定到指定硬件设备的某个 IO 通道（如将 'GVL_HW_IO.Module0_Input1' 绑定到 'High_Speed_IO_Module' 的 'IN0'）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_name": {"type": "string", "description": "设备节点名称或路径。"},
                "channel": {"type": "string", "description": "硬件通道名称（可通过 codesys_get_devices_io 查得）。"},
                "variable": {"type": "string", "description": "要绑定的变量全路径（传空字符串可清除绑定）。"},
            },
            "required": ["device_name", "channel", "variable"],
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_list_libraries",
        "description": "查询当前工程 Library Manager / 库管理器 中全部已引用的库（名称、命名空间、版本号、占位符默认与实际解析版本），跨中英文通用。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "codesys_search_library_repo",
        "description": "按关键词/厂商搜索本机 CODESYS 库仓库中全部已安装的库，返回库标题、版本号、厂商、命名空间、完整显示名与磁盘路径。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "可选，模糊匹配库名/标题/厂商/版本（如 'SM3'、'Standard'、'Util'、'CAA'）。"},
                "company": {"type": "string", "description": "可选，按厂商过滤（如 'System'、'3S'、'Leadshine'）。"},
                "max_results": {"type": "integer", "description": "最大返回条数，默认 50。"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_manage_library",
        "description": "直接管理当前工程的库管理器：添加库 (add_library)、添加占位符 (add_placeholder)、重定向占位符版本 (set_redirection)、清除重定向 (clear_redirection) 或移除库引用 (remove)。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "operation": {"type": "string", "enum": ["add_library", "add_placeholder", "set_redirection", "clear_redirection", "remove"]},
                "library_title": {"type": "string", "description": "库标题或完整 displayname（如 'Util' 或 'Util, 3.5.15.0 (System)'）。"},
                "version": {"type": "string", "description": "可选，精确版本号（如 '3.5.15.0'，留空自动选用仓库最新版）。"},
                "company": {"type": "string", "description": "可选，同名库多厂商时用于精准匹配。"},
                "placeholder_name": {"type": "string", "description": "占位符名称（如 'Standard'、'SM3_Basic'，可省略 '#' 前缀）。"},
            },
            "required": ["operation"],
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_inspect_library",
        "description": "在不关闭主工程的前提下后台静默打开指定库，提取库元信息、依赖、完整符号目录树，并对明文 .library 提取全部 FB/Function/DUT 引脚声明（可选导出为 .md 或 .json 文件供查阅）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "library_title": {"type": "string", "description": "库标题、占位符名，或本地 .library/.compiled-library 文件绝对路径。"},
                "version": {"type": "string", "description": "可选，指定库版本号（留空优先匹配当前工程实际解析版本，其次选仓库最新版）。"},
                "company": {"type": "string", "description": "可选，按厂商过滤。"},
                "symbol_filter": {"type": "string", "description": "可选，按符号名/路径模糊过滤（如 'TON'、'MC_Move'）。"},
                "export_path": {"type": "string", "description": "可选，将提取的接口文档导出保存到指定 .md 或 .json 路径。"},
                "max_symbols": {"type": "integer", "description": "最大返回符号数，默认 60。"},
            },
            "required": ["library_title"],
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_manage_devices",
        "description": "硬件树与设备库管理：搜索本机已安装硬件设备库 (search_repo)，按 DeviceID 往控制器/EtherCAT 总线下添加从站或伺服轴 (add)、更新设备版本 (update) 或移除从站 (remove，内置顶层主控防误删保护)。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "operation": {"type": "string", "enum": ["search_repo", "add", "update", "remove"]},
                "query": {"type": "string", "description": "search_repo 关键词（匹配设备名、厂商、订货号、DeviceID）。"},
                "vendor": {"type": "string", "description": "search_repo 厂商过滤。"},
                "max_results": {"type": "integer", "description": "search_repo 最大返回条数，默认 40。"},
                "parent_device": {"type": "string", "description": "add 时的父总线或控制器名称/路径（如 'EtherCAT_Master_Leadshine_A'、'Device'）。"},
                "name": {"type": "string", "description": "add 时新设备的实例名称。"},
                "target_device": {"type": "string", "description": "update/remove 时的目标设备名称或路径。"},
                "device_type": {"type": ["integer", "string"], "description": "设备类型编号（从 search_repo 或现有设备 device_id.type 获取）。"},
                "device_id": {"type": "string", "description": "设备 ID 字符串（如 '4321_0000029200000001'）。"},
                "device_version": {"type": "string", "description": "设备版本字符串（如 'Revision=16#00000001' 或 '3.5.15.20'）。"},
                "index": {"type": "integer", "description": "可选，add 时插入到父节点下的位置索引。"},
            },
            "required": ["operation"],
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_device_parameters",
        "description": "读取或批量修改硬件设备、EtherCAT 主从站或 SoftMotion 伺服轴参数（如 MasterCycleTime、bVirtual、dwRatioTechUnitsDenom 电子齿轮比、fSWMaxVelocity 最大速度等），写入时自动回读并返回 old -> new 对照。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_name": {"type": "string", "description": "目标设备或伺服轴名称/路径。"},
                "operation": {"type": "string", "enum": ["read", "write"], "description": "操作类型，默认 read。"},
                "query": {"type": "string", "description": "read 时按参数名/ID/描述过滤（如 'Ratio'、'Velocity'、'Cycle'、'Virtual'）。"},
                "max_results": {"type": "integer", "description": "read 最大返回参数条数，默认 80。"},
                "updates": {
                    "type": "array",
                    "description": "write 时的批量修改清单，每项含 param_id 或 name 以及新 value。",
                    "items": {
                        "type": "object",
                        "properties": {
                            "param_id": {"type": "string"},
                            "name": {"type": "string"},
                            "value": {"type": "string"},
                        },
                        "required": ["value"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["device_name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_search_code",
        "description": "全工程代码全文搜索与变量交叉引用（返回每个命中对象路径、声明/实现区、精确行号、读写性质及代码行内容）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "要搜索的变量名、功能块名或正则表达式。"},
                "regex": {"type": "boolean", "description": "是否按正则匹配，默认 false。"},
                "case_sensitive": {"type": "boolean", "description": "是否区分大小写，默认 false。"},
                "max_results": {"type": "integer", "description": "最大返回条数，默认 100。"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "codesys_build",
        "description": "调用当前 CODESYS/OEM IDE 原生编译器编译活跃 Application，返回结构化的编译错误（Error）和警告（Warning）列表。",
        "inputSchema": {
            "type": "object",
            "properties": {"clean": {"type": "boolean", "description": "是否先执行清理再全量重编，默认 false。"}},
            "additionalProperties": False,
        },
    },
]


def dispatch_tool(name: str, args: dict) -> dict:
    if name == "codesys_list_ides":
        ides = discover_codesys_ides()
        return {"ok": True, "count": len(ides), "ides": ides}

    if name == "codesys_status":
        cmd_dir, _, _ = get_ipc_dirs()
        ipc_root = str(cmd_dir.parent)
        hb = read_heartbeat()
        if not hb:
            return {"ok": True, "connected": False, "ipc_dir": ipc_root, "message": "未检测到 CODESYS Watcher 心跳"}
        if hb.get("alive"):
            ping_res = send_ipc("ping", {}, timeout=8.0)
            if ping_res.get("ok"):
                proj_p = ping_res.get("project_path", "")
                mirror_p = str(Path(proj_p).parent / "src_mirror") if proj_p else ""
                return {
                    "ok": True,
                    "connected": True,
                    "ipc_dir": ipc_root,
                    "mirror_dir": mirror_p,
                    "mirror_exists": bool(mirror_p and Path(mirror_p).exists()),
                    **ping_res,
                }
        return {"ok": True, "connected": False, "ipc_dir": ipc_root, "last_heartbeat": hb}

    if name == "codesys_start_ide":
        return start_codesys_ide(
            ide_query=args.get("ide_query", ""),
            exe_path=args.get("exe_path", ""),
            profile=args.get("profile", ""),
            project_path=args.get("project_path", ""),
            wait_seconds=float(args.get("wait_seconds", 45.0)),
        )

    if name == "codesys_sync_pull":
        return pull_from_ide(
            mirror_override=args.get("mirror_dir", ""),
            commit_message=args.get("commit_message", ""),
        )

    if name == "codesys_sync_push":
        return push_to_ide(
            mirror_override=args.get("mirror_dir", ""),
            target_filter=args.get("target", ""),
            allow_delete=bool(args.get("allow_delete", False)),
            auto_build=bool(args.get("auto_build", False)),
            auto_save=bool(args.get("auto_save", False)),
        )

    if name == "codesys_diff":
        return get_mirror_diff(
            mirror_override=args.get("mirror_dir", ""),
            pull_first=bool(args.get("pull_first", False)),
            target_filter=args.get("target", ""),
        )

    ipc_mapping = {
        "codesys_open_project": ("open_project", 60.0),
        "codesys_save_project": ("save_project", 30.0),
        "codesys_close_project": ("close_project", 20.0),
        "codesys_get_tree": ("get_tree", 25.0),
        "codesys_read_object": ("read_object", 15.0),
        "codesys_write_object": ("write_object", 20.0),
        "codesys_replace_text": ("replace_text", 20.0),
        "codesys_create_object": ("create_object", 20.0),
        "codesys_delete_object": ("delete_object", 15.0),
        "codesys_rename_object": ("rename_object", 15.0),
        "codesys_import_xml": ("import_xml", 60.0),
        "codesys_export_xml": ("export_xml", 60.0),
        "codesys_list_tasks": ("list_tasks", 15.0),
        "codesys_manage_task_calls": ("manage_task_calls", 15.0),
        "codesys_get_devices_io": ("get_devices_io", 25.0),
        "codesys_set_io_mapping": ("set_io_mapping", 15.0),
        "codesys_list_libraries": ("list_libraries", 20.0),
        "codesys_search_library_repo": ("search_library_repo", 30.0),
        "codesys_manage_library": ("manage_library", 25.0),
        "codesys_inspect_library": ("inspect_library", 45.0),
        "codesys_manage_devices": ("manage_devices", 30.0),
        "codesys_device_parameters": ("device_parameters", 20.0),
        "codesys_search_code": ("search_code", 30.0),
        "codesys_build": ("build", 120.0),
    }

    if name in ipc_mapping:
        action, timeout = ipc_mapping[name]
        res = send_ipc(
            action,
            args,
            timeout=timeout,
            handle_ok_dialogs=(name in ("codesys_open_project", "codesys_import_xml")),
        )
        if res.get("ok") and name in (
            "codesys_write_object",
            "codesys_replace_text",
            "codesys_create_object",
            "codesys_delete_object",
            "codesys_rename_object",
        ):
            _auto_mirror_after_mutation(name, res)
        return res

    return {"ok": False, "error": f"未知工具：{name}"}


def write_rpc(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle_request(req: dict) -> None:
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}

    if req_id is None:
        return

    if method == "initialize":
        client_ver = params.get("protocolVersion", "2024-11-05")
        write_rpc({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": client_ver,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "codesys-universal-mcp", "version": "2.1.0"},
            },
        })
        return

    if method == "ping":
        write_rpc({"jsonrpc": "2.0", "id": req_id, "result": {}})
        return

    if method == "tools/list":
        write_rpc({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
        return

    if method == "tools/call":
        tname = params.get("name", "")
        targs = params.get("arguments") or {}
        try:
            res = dispatch_tool(tname, targs)
            is_err = not bool(res.get("ok", False))
            write_rpc({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                    "isError": is_err,
                },
            })
        except Exception as exc:
            write_rpc({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)}],
                    "isError": True,
                },
            })
        return

    write_rpc({
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    })


def main() -> None:
    cmd_dir, _, _ = get_ipc_dirs()
    log_err(f"Universal CODESYS MCP Server v2.1 started. Tools={len(TOOLS)}, IPC={cmd_dir.parent}")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as e:
            log_err(f"Invalid JSON input: {e}")
            continue
        handle_request(req)


if __name__ == "__main__":
    main()
