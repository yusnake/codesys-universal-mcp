# -*- coding: utf-8 -*-
"""
通用 CODESYS V3.5 / OEM IDE 内置常驻 MCP Watcher 脚本
兼容性：
  - 同时兼容 IronPython 2.7 (CODESYS V3.5 SP11~SP17 / 雷赛 / 汇川 / 禾川等)
    与 IronPython 3.4 / Python 3.x (CODESYS V3.5 SP18~SP22+)
  - 非阻塞 WinForms.Timer 常驻（不锁定 IDE 界面，不阻碍工程师随时手动编辑、Alt+F8 下载），
    在 --noUI 无界面环境下自动降级为事件循环。
  - 所有系统对象（Application、Task Configuration、Library Manager、Device）均优先按
    CODESYS 标准 TypeGuid 识别，完全不依赖中英文界面语言！

严格安全边界：
  仅执行离线工程代码读写、局部替换、任务配置、硬件树与 IO 映射读写、库查询、
  XML 导入导出、全文检索、原生编译与保存；严禁包含任何在线登录、下载程序、
  变量强置或启停 PLC 的接口。
"""

import codecs
import difflib
import json
import os
import re
import sys
import time
import traceback

PY2 = sys.version_info[0] < 3
TEXT_TYPE = unicode if PY2 else str  # noqa: F821

try:
    from System.Diagnostics import Process
    _CUR_PROC = Process.GetCurrentProcess()
    MY_PID = int(_CUR_PROC.Id)
    IDE_PROC_NAME = _CUR_PROC.ProcessName
    try:
        IDE_EXE_PATH = _CUR_PROC.MainModule.FileName
    except Exception:
        IDE_EXE_PATH = ""
except Exception:
    MY_PID = os.getpid()
    IDE_PROC_NAME = "CODESYS"
    IDE_EXE_PATH = ""

# 通用 IPC 根目录（支持通过环境变量 CODESYS_MCP_IPC_DIR 隔离多实例或沙盒测试）
IPC_ROOT = os.environ.get(
    "CODESYS_MCP_IPC_DIR",
    os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "CodesysMCP"),
)
CMD_DIR = os.path.join(IPC_ROOT, "commands")
RES_DIR = os.path.join(IPC_ROOT, "results")
HEARTBEAT_FILE = os.path.join(IPC_ROOT, "heartbeat.json")

for _d in (IPC_ROOT, CMD_DIR, RES_DIR):
    if not os.path.exists(_d):
        os.makedirs(_d)

# CODESYS V3.5 标准对象 TypeGuid（跨语言、跨所有 OEM 通用）
GUID_POU = "6f9dac99-8de1-4efc-8465-68ac443b7d08"
GUID_ACTION = "8ac092e5-3128-4e26-9e7e-11016c6684f2"
GUID_METHOD = "f8a58466-d7f6-439f-bbb8-d4600e41d099"
GUID_PROPERTY = "5a3b8626-d3e9-4f37-98b5-66420063d91e"
GUID_GVL = "ffbfa93a-b94d-45fc-a329-229860183b1d"
GUID_PERSISTENT = "261bd6e6-249c-4232-bb6f-84c2fbeef430"
GUID_DUT = "2db5746d-d284-4425-9f7f-2663a34b0ebc"
GUID_FOLDER = "738bea1e-99bb-4f04-90bb-a7a567e74e3a"
GUID_TASK_CONFIG = "ae1de277-a207-4a28-9efb-456c06bd52f3"
GUID_TASK = "98a2708a-9b18-4f31-82ed-a1465b24fa2d"
GUID_APP = "639b491f-5557-464c-af91-1471bac9f549"
GUID_DEVICE = "225bfe47-7336-4dbc-9419-4105a7c831fa"
GUID_LIBMAN = "adb5cb65-8e1d-4a00-b70a-375ea27582f3"
GUID_IMPLICIT_CHECK = "c3fc9989-e24b-4002-a2c7-827a0a2595f4"
GUID_SOFTMOTION_AXIS = "085766fd-043e-4545-8e8d-d651d56d5d3b"
GUID_COMPILED_POU = "e6a830b2-1151-4cd6-a57f-050f707b24a7"
GUID_COMPILED_VISU = "f18bec89-9fef-401d-9953-2f11739a6808"

KNOWN_TYPE_GUIDS = {
    GUID_POU: "POU",
    GUID_ACTION: "Action",
    GUID_METHOD: "Method",
    GUID_PROPERTY: "Property",
    GUID_GVL: "GVL",
    GUID_PERSISTENT: "PersistentVars",
    GUID_DUT: "DUT",
    GUID_FOLDER: "Folder",
    GUID_TASK_CONFIG: "TaskConfig",
    GUID_TASK: "Task",
    GUID_APP: "Application",
    GUID_DEVICE: "Device",
    GUID_LIBMAN: "LibraryManager",
    GUID_IMPLICIT_CHECK: "ImplicitCheck",
    GUID_SOFTMOTION_AXIS: "SoftMotionAxis",
    GUID_COMPILED_POU: "CompiledPOU",
    GUID_COMPILED_VISU: "CompiledVisu",
}


def u(val):
    """Python 2.7 / Python 3.x 通用的安全 Unicode 文本转换。"""
    if val is None:
        return u""
    if isinstance(val, TEXT_TYPE):
        return val
    if PY2:
        try:
            return unicode(val)  # noqa: F821
        except Exception:
            try:
                return str(val).decode("utf-8", "replace")
            except Exception:
                return repr(val).decode("ascii", "replace")
    else:
        if isinstance(val, bytes):
            return val.decode("utf-8", "replace")
        try:
            return str(val)
        except Exception:
            return repr(val)


def ide_log(msg):
    """在 IDE 底部消息窗口实时播报 MCP 改动状态。"""
    try:
        system.write_message(Severity.Information, u"[CODESYS MCP] " + u(msg))
    except Exception:
        pass


def atomic_write_json(path, obj):
    tmp = path + ".tmp"
    text = json.dumps(obj, ensure_ascii=False)
    if PY2 and not isinstance(text, TEXT_TYPE):
        text = text.decode("utf-8", "replace")
    with codecs.open(tmp, "w", "utf-8") as f:
        f.write(text)
    for _ in range(3):
        try:
            if os.path.exists(path):
                os.remove(path)
            os.rename(tmp, path)
            return
        except Exception:
            time.sleep(0.015)
    # 兜底直接覆写
    with codecs.open(path, "w", "utf-8") as f:
        f.write(text)
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
    except Exception:
        pass


def get_primary_project():
    try:
        return projects.primary
    except Exception:
        return None


def get_obj_guid(obj):
    try:
        return u(obj.type).lower().strip("{}")
    except Exception:
        return u""


def get_obj_type_name(obj):
    g = get_obj_guid(obj)
    return KNOWN_TYPE_GUIDS.get(g, g or u"Unknown")


def safe_children(node):
    try:
        return list(node.get_children(False))
    except Exception:
        return []


def iter_subtree(node):
    """深度优先遍历对象树（跳过 Task Configuration 下重复的调用引用节点由调用方按需过滤）。"""
    for ch in safe_children(node):
        yield ch
        for sub in iter_subtree(ch):
            yield sub


def get_active_app(proj):
    if proj is None:
        return None
    try:
        app = proj.active_application
        if app is not None:
            return app
    except Exception:
        pass
    # 跨语言兜底：按 Application TypeGuid 搜索
    for obj in iter_subtree(proj):
        if get_obj_guid(obj) == GUID_APP:
            return obj
    return None


def get_obj_path(obj, stop_at=None):
    parts = []
    cur = obj
    guard = 0
    while cur is not None and guard < 40:
        guard += 1
        if stop_at is not None and cur == stop_at:
            break
        try:
            nm = u(cur.get_name())
            if nm:
                parts.append(nm)
        except Exception:
            break
        try:
            cur = cur.parent
        except Exception:
            break
    parts.reverse()
    return u"/".join(parts)


def make_unified_diff(old_text, new_text, label):
    old_lines = u(old_text).replace(u"\r\n", u"\n").splitlines(True)
    new_lines = u(new_text).replace(u"\r\n", u"\n").splitlines(True)
    diff_lines = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=u"a/" + u(label),
            tofile=u"b/" + u(label),
            n=3,
        )
    )
    added = sum(1 for ln in diff_lines if ln.startswith(u"+") and not ln.startswith(u"+++"))
    removed = sum(1 for ln in diff_lines if ln.startswith(u"-") and not ln.startswith(u"---"))
    return u"".join(diff_lines), added, removed


def resolve_object(proj, target, prefer_device=False):
    """按斜杠路径或精确名称定位对象，自动规避 Task Configuration 下的同名引用节点。"""
    if proj is None:
        raise ValueError(u"当前没有打开任何工程，请先打开 .project 文件。")
    target = u(target).strip().strip(u"/")
    app = get_active_app(proj)
    if not target:
        return app if (app is not None and not prefer_device) else proj

    search_root = proj if prefer_device else (app if app is not None else proj)

    # 1. 斜杠路径匹配
    if u"/" in target:
        segs = [s for s in target.split(u"/") if s]
        leaf = segs[-1]
        cands = list(search_root.find(leaf, True))
        if not cands and search_root != proj:
            cands = list(proj.find(leaf, True))
        matches = []
        for c in cands:
            rel_p = get_obj_path(c, stop_at=app) if app is not None else u""
            full_p = get_obj_path(c)
            if (
                rel_p == target
                or full_p == target
                or rel_p.endswith(u"/" + target)
                or full_p.endswith(u"/" + target)
            ):
                matches.append(c)
        if prefer_device and len(matches) > 1:
            dev_only = [m for m in matches if getattr(m, "is_device", False)]
            if len(dev_only) == 1:
                return dev_only[0]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            paths = [get_obj_path(m, stop_at=None if prefer_device else app) for m in matches]
            raise ValueError(u"匹配到多个对象，请提供更完整路径：" + u", ".join(paths))
        raise ValueError(u"未找到路径对应的对象：" + target)

    # 2. 按名称匹配
    cands = list(search_root.find(target, True))
    if not cands and search_root != proj:
        cands = list(proj.find(target, True))
    if not cands:
        raise ValueError(u"未找到对象：" + target)
    if prefer_device:
        dev_only = [c for c in cands if getattr(c, "is_device", False) or get_obj_guid(c) in (GUID_DEVICE, GUID_SOFTMOTION_AXIS)]
        if len(dev_only) == 1:
            return dev_only[0]
        if dev_only:
            cands = dev_only
    if len(cands) == 1:
        return cands[0]

    # 过滤掉 Task Configuration 下的调用引用
    non_task = []
    for c in cands:
        p_full = get_obj_path(c)
        p_rel = get_obj_path(c, stop_at=app) if app is not None else p_full
        if (u"Task Configuration/" not in p_full) and (not p_rel.startswith(u"Task Configuration/")) and (get_obj_guid(c) != GUID_TASK):
            non_task.append(c)
    if len(non_task) == 1:
        return non_task[0]

    textual = [c for c in non_task if getattr(c, "has_textual_declaration", False) or getattr(c, "has_textual_implementation", False)]
    if len(textual) == 1:
        return textual[0]

    paths = [get_obj_path(c, stop_at=app) for c in cands]
    raise ValueError(u"名称 '" + target + u"' 存在多个同名对象，请使用完整路径区分：" + u", ".join(paths))


def build_tree_nodes(node, root_stop):
    items = []
    for ch in safe_children(node):
        info = {
            "name": u(ch.get_name()),
            "path": get_obj_path(ch, stop_at=root_stop),
            "type": get_obj_type_name(ch),
            "has_decl": bool(getattr(ch, "has_textual_declaration", False)),
            "has_impl": bool(getattr(ch, "has_textual_implementation", False)),
        }
        sub = build_tree_nodes(ch, root_stop)
        if sub:
            info["children"] = sub
        items.append(info)
    return items


# =========================================================================================
# 全部离线工程命令处理器
# =========================================================================================
def handle_ping(params):
    proj = get_primary_project()
    app = get_active_app(proj)
    return {
        "ok": True,
        "pid": MY_PID,
        "ide_name": u(IDE_PROC_NAME),
        "ide_exe": u(IDE_EXE_PATH),
        "python_version": u(sys.version),
        "ui_present": bool(getattr(system, "ui_present", False)),
        "project_path": u(proj.path) if proj is not None else u"",
        "project_dirty": bool(getattr(proj, "dirty", False)) if proj is not None else False,
        "active_application": u(app.get_name()) if app is not None else u"",
    }


def handle_open_project(params):
    path = u(params.get("path", "")).strip()
    if not path or not os.path.exists(path):
        return {"ok": False, "error": u"工程文件不存在：" + path}
    proj = get_primary_project()
    if proj is not None:
        if os.path.normcase(u(proj.path)) == os.path.normcase(path):
            app = get_active_app(proj)
            return {
                "ok": True,
                "message": u"该工程已处于打开状态",
                "project_path": u(proj.path),
                "active_application": u(app.get_name()) if app is not None else u"",
            }
        proj.close()

    old_ph = getattr(system, "prompt_handling", None)
    old_sph = getattr(system, "script_prompt_handling", None)
    try:
        # 兼容 SP17+ 新版 ScriptPromptHandling
        try:
            sph_sup = getattr(ScriptPromptHandling, "SuppressPrompts")
            system.script_prompt_handling = sph_sup
        except Exception:
            pass
        # 兼容 SP11~SP16 旧版 PromptHandling
        try:
            ph_none = getattr(PromptHandling, "None")
            system.prompt_handling = ph_none
        except Exception:
            pass
        try:
            flags = VersionUpdateFlags.NoUpdates | VersionUpdateFlags.SilentMode
            proj = projects.open(path, update_flags=flags)
        except Exception:
            proj = projects.open(path)
    finally:
        if old_sph is not None:
            try:
                system.script_prompt_handling = old_sph
            except Exception:
                pass
        if old_ph is not None:
            try:
                system.prompt_handling = old_ph
            except Exception:
                pass
    app = get_active_app(proj)
    ide_log(u"[打开工程] " + u(proj.path))
    return {
        "ok": True,
        "message": u"工程打开成功",
        "project_path": u(proj.path),
        "active_application": u(app.get_name()) if app is not None else u"",
    }


def handle_save_project(params):
    proj = get_primary_project()
    if proj is None:
        return {"ok": False, "error": u"当前没有打开的工程"}
    save_as = u(params.get("save_as_path", "")).strip()
    if save_as:
        proj.save_as(save_as)
        ide_log(u"[另存工程] " + save_as)
        return {"ok": True, "message": u"工程已另存为", "project_path": u(proj.path)}
    proj.save()
    ide_log(u"[保存工程] " + u(proj.path))
    return {"ok": True, "message": u"工程保存成功", "project_path": u(proj.path)}


def handle_close_project(params):
    proj = get_primary_project()
    if proj is None:
        return {"ok": True, "message": u"当前无已打开工程"}
    p = u(proj.path)
    proj.close()
    ide_log(u"[关闭工程] " + p)
    return {"ok": True, "message": u"工程已关闭", "closed_path": p}


def handle_get_tree(params):
    proj = get_primary_project()
    if proj is None:
        return {"ok": False, "error": u"当前没有打开的工程"}
    app = get_active_app(proj)
    root_path = u(params.get("root_path", "")).strip()
    if root_path == u"/" or root_path.lower() == u"project":
        root_node = proj
        stop_node = None
    elif root_path:
        root_node = resolve_object(proj, root_path)
        stop_node = app if (app is not None and not get_obj_path(root_node).startswith(u"Device")) else None
    else:
        root_node = app if app is not None else proj
        stop_node = root_node
    return {
        "ok": True,
        "project_path": u(proj.path),
        "root": u(root_node.get_name()) if hasattr(root_node, "get_name") else u"Project",
        "tree": build_tree_nodes(root_node, stop_node),
    }


def handle_read_object(params):
    proj = get_primary_project()
    obj = resolve_object(proj, params.get("target", ""))
    app = get_active_app(proj)
    has_decl = bool(getattr(obj, "has_textual_declaration", False))
    has_impl = bool(getattr(obj, "has_textual_implementation", False))
    return {
        "ok": True,
        "name": u(obj.get_name()),
        "path": get_obj_path(obj, stop_at=app),
        "type": get_obj_type_name(obj),
        "has_declaration": has_decl,
        "has_implementation": has_impl,
        "declaration": u(obj.textual_declaration.text) if has_decl else u"",
        "implementation": u(obj.textual_implementation.text) if has_impl else u"",
    }


def handle_write_object(params):
    proj = get_primary_project()
    obj = resolve_object(proj, params.get("target", ""))
    app = get_active_app(proj)
    obj_path = get_obj_path(obj, stop_at=app)
    updated = []
    diffs = []
    total_add = 0
    total_del = 0

    if "declaration" in params and params["declaration"] is not None:
        if not getattr(obj, "has_textual_declaration", False):
            return {"ok": False, "error": u"目标对象不支持文本声明区：" + obj_path}
        old_d = u(obj.textual_declaration.text)
        new_d = u(params["declaration"])
        d_txt, a, r = make_unified_diff(old_d, new_d, obj_path + u" [declaration]")
        obj.textual_declaration.replace(new_d)
        updated.append("declaration")
        if d_txt:
            diffs.append(d_txt)
        total_add += a
        total_del += r

    if "implementation" in params and params["implementation"] is not None:
        if not getattr(obj, "has_textual_implementation", False):
            return {"ok": False, "error": u"目标对象不支持文本实现区（可能为图形语言或 GVL/DUT）：" + obj_path}
        old_i = u(obj.textual_implementation.text)
        new_i = u(params["implementation"])
        d_txt, a, r = make_unified_diff(old_i, new_i, obj_path + u" [implementation]")
        obj.textual_implementation.replace(new_i)
        updated.append("implementation")
        if d_txt:
            diffs.append(d_txt)
        total_add += a
        total_del += r

    ide_log(u"[修改] %s (+%d/-%d 行)" % (obj_path, total_add, total_del))
    return {
        "ok": True,
        "name": u(obj.get_name()),
        "path": obj_path,
        "updated": updated,
        "lines_added": total_add,
        "lines_removed": total_del,
        "diff": u"\n".join(diffs),
    }


def handle_replace_text(params):
    """局部精确字符串替换（支持 declaration / implementation / both），直接返回 Unified Diff。"""
    proj = get_primary_project()
    obj = resolve_object(proj, params.get("target", ""))
    app = get_active_app(proj)
    obj_path = get_obj_path(obj, stop_at=app)

    old_str = u(params.get("old_text", ""))
    new_str = u(params.get("new_text", ""))
    section = u(params.get("section", "both")).lower()
    replace_all = bool(params.get("replace_all", False))
    if not old_str:
        return {"ok": False, "error": u"old_text 不能为空"}

    def _do_replace(src_text):
        src_norm = src_text.replace(u"\r\n", u"\n")
        old_norm = old_str.replace(u"\r\n", u"\n")
        new_norm = new_str.replace(u"\r\n", u"\n")
        cnt = src_norm.count(old_norm)
        if cnt == 0:
            return src_text, 0
        if replace_all:
            return src_norm.replace(old_norm, new_norm), cnt
        return src_norm.replace(old_norm, new_norm, 1), 1

    replaced_count = 0
    diffs = []
    total_add = 0
    total_del = 0
    updated = []

    if section in (u"declaration", u"both") and getattr(obj, "has_textual_declaration", False):
        cur = u(obj.textual_declaration.text)
        nxt, c = _do_replace(cur)
        if c > 0:
            d_txt, a, r = make_unified_diff(cur, nxt, obj_path + u" [declaration]")
            obj.textual_declaration.replace(nxt)
            replaced_count += c
            updated.append("declaration")
            if d_txt:
                diffs.append(d_txt)
            total_add += a
            total_del += r

    if section in (u"implementation", u"both") and getattr(obj, "has_textual_implementation", False):
        cur = u(obj.textual_implementation.text)
        nxt, c = _do_replace(cur)
        if c > 0:
            d_txt, a, r = make_unified_diff(cur, nxt, obj_path + u" [implementation]")
            obj.textual_implementation.replace(nxt)
            replaced_count += c
            updated.append("implementation")
            if d_txt:
                diffs.append(d_txt)
            total_add += a
            total_del += r

    if replaced_count == 0:
        return {"ok": False, "error": u"在目标对象 '" + obj_path + u"' 中未找到匹配的 old_text"}

    ide_log(u"[局部替换] %s (%d处, +%d/-%d 行)" % (obj_path, replaced_count, total_add, total_del))
    return {
        "ok": True,
        "path": obj_path,
        "replaced_count": replaced_count,
        "updated": updated,
        "lines_added": total_add,
        "lines_removed": total_del,
        "diff": u"\n".join(diffs),
    }


def handle_create_object(params):
    proj = get_primary_project()
    if proj is None:
        return {"ok": False, "error": u"当前没有打开的工程"}
    parent_str = u(params.get("parent", "")).strip()
    parent_obj = resolve_object(proj, parent_str) if parent_str else (get_active_app(proj) or proj)
    name = u(params.get("name", "")).strip()
    kind = u(params.get("kind", "")).strip()
    if not name:
        return {"ok": False, "error": u"对象名称不能为空"}

    if kind == u"Folder":
        obj = parent_obj.create_folder(name)
    elif kind == u"GVL":
        obj = parent_obj.create_gvl(name)
    elif kind == u"DUT":
        dt_str = u(params.get("dut_type", "Structure"))
        dt_map = {
            u"Structure": DutType.Structure,
            u"Enumeration": DutType.Enumeration,
            u"Alias": DutType.Alias,
            u"Union": DutType.Union,
        }
        obj = parent_obj.create_dut(name, dt_map.get(dt_str, DutType.Structure))
    elif kind == u"POU":
        pt_str = u(params.get("pou_type", "Program"))
        pt_map = {
            u"Program": PouType.Program,
            u"FunctionBlock": PouType.FunctionBlock,
            u"Function": PouType.Function,
        }
        ptype = pt_map.get(pt_str, PouType.Program)
        if ptype == PouType.Function:
            ret_t = u(params.get("return_type", "BOOL")) or u"BOOL"
            obj = parent_obj.create_pou(name, ptype, return_type=ret_t)
        else:
            obj = parent_obj.create_pou(name, ptype)
    elif kind == u"Action":
        obj = parent_obj.create_action(name)
    elif kind == u"Method":
        ret_t = u(params.get("return_type", ""))
        if ret_t:
            obj = parent_obj.create_method(name, return_type=ret_t)
        else:
            obj = parent_obj.create_method(name)
    elif kind == u"Property":
        ret_t = u(params.get("return_type", "BOOL")) or u"BOOL"
        obj = parent_obj.create_property(name, return_type=ret_t)
    else:
        return {"ok": False, "error": u"不支持的 kind 类型：" + kind}

    if obj is None:
        found_new = list(parent_obj.find(name, False))
        if found_new:
            obj = found_new[0]
        else:
            return {"ok": False, "error": u"创建对象后未能定位到新对象：" + name}

    if params.get("declaration") is not None and getattr(obj, "has_textual_declaration", False):
        obj.textual_declaration.replace(u(params["declaration"]))
    if params.get("implementation") is not None and getattr(obj, "has_textual_implementation", False):
        obj.textual_implementation.replace(u(params["implementation"]))

    app = get_active_app(proj)
    obj_path = get_obj_path(obj, stop_at=app)
    ide_log(u"[新建] " + obj_path + u" (" + get_obj_type_name(obj) + u")")
    return {
        "ok": True,
        "name": u(obj.get_name()),
        "path": obj_path,
        "type": get_obj_type_name(obj),
    }


def handle_delete_object(params):
    proj = get_primary_project()
    obj = resolve_object(proj, params.get("target", ""))
    app = get_active_app(proj)
    p = get_obj_path(obj, stop_at=app)
    obj.remove()
    ide_log(u"[删除] " + p)
    return {"ok": True, "deleted_path": p}


def handle_rename_object(params):
    proj = get_primary_project()
    obj = resolve_object(proj, params.get("target", ""))
    app = get_active_app(proj)
    old_path = get_obj_path(obj, stop_at=app)
    new_name = u(params.get("new_name", "")).strip()
    new_parent_str = u(params.get("new_parent", "")).strip()
    if not new_name and not new_parent_str:
        return {"ok": False, "error": u"必须提供 new_name 或 new_parent 至少一项"}

    if new_name and new_name != u(obj.get_name()):
        obj.rename(new_name)
    if new_parent_str:
        dst = resolve_object(proj, new_parent_str) if new_parent_str != u"/" else (app or proj)
        obj.move(dst)

    new_path = get_obj_path(obj, stop_at=app)
    ide_log(u"[重命名/移动] " + old_path + u" -> " + new_path)
    return {"ok": True, "old_path": old_path, "new_path": new_path, "name": u(obj.get_name())}


def handle_import_xml(params):
    proj = get_primary_project()
    if proj is None:
        return {"ok": False, "error": u"当前没有打开的工程"}
    xml_path = u(params.get("xml_path", "")).strip()
    if not xml_path or not os.path.exists(xml_path):
        return {"ok": False, "error": u"XML 文件不存在：" + xml_path}
    target_parent = u(params.get("target_parent", "")).strip()
    parent_obj = resolve_object(proj, target_parent) if target_parent else (get_active_app(proj) or proj)
    last_err = None
    imported = False
    for fn in (
        lambda: parent_obj.import_xml(xml_path, import_folder_structure=True),
        lambda: parent_obj.import_xml(xml_path),
        lambda: proj.import_xml(xml_path, import_folder_structure=True),
        lambda: proj.import_xml(xml_path),
    ):
        try:
            fn()
            imported = True
            break
        except Exception as ex:
            last_err = ex
    if not imported:
        return {"ok": False, "error": u"PLCopenXML 导入失败：" + u(last_err)}
    ide_log(u"[导入XML] " + xml_path)
    return {"ok": True, "message": u"PLCopenXML 导入完成", "xml_path": xml_path}


def handle_export_xml(params):
    proj = get_primary_project()
    if proj is None:
        return {"ok": False, "error": u"当前没有打开的工程"}
    xml_path = u(params.get("xml_path", "")).strip()
    if not xml_path:
        return {"ok": False, "error": u"请提供导出目标 xml_path"}
    parent_dir = os.path.dirname(xml_path)
    if parent_dir and not os.path.exists(parent_dir):
        os.makedirs(parent_dir)
    target = u(params.get("target", "")).strip()
    obj = resolve_object(proj, target) if target else (get_active_app(proj) or proj)
    recursive = bool(params.get("recursive", True))
    last_err = None
    exported = False
    for fn in (
        lambda: proj.export_xml([obj], xml_path, recursive=recursive, export_folder_structure=True),
        lambda: proj.export_xml([obj], xml_path, recursive=recursive),
        lambda: obj.export_xml(xml_path, recursive=recursive),
        lambda: obj.export_xml(xml_path),
    ):
        try:
            fn()
            exported = True
            break
        except Exception as ex:
            last_err = ex
    if not exported:
        return {"ok": False, "error": u"PLCopenXML 导出失败：" + u(last_err)}
    ide_log(u"[导出XML] " + xml_path)
    return {"ok": True, "message": u"PLCopenXML 导出完成", "xml_path": xml_path}


# =========================================================================================
# 社区高阶工具：Task 调度、硬件树与 IO 映射、库管理器、全工程搜索
# =========================================================================================
def _find_task_config(proj):
    app = get_active_app(proj)
    search_root = app if app is not None else proj
    for obj in iter_subtree(search_root):
        if get_obj_guid(obj) == GUID_TASK_CONFIG:
            return obj
    return None


def handle_list_tasks(params):
    proj = get_primary_project()
    if proj is None:
        return {"ok": False, "error": u"当前没有打开的工程"}
    tc = _find_task_config(proj)
    if tc is None:
        return {"ok": False, "error": u"未找到 Task Configuration 节点"}
    tasks = []
    for t in safe_children(tc):
        if get_obj_guid(t) != GUID_TASK:
            continue
        pous = []
        if hasattr(t, "pous"):
            try:
                pous = [u(x) for x in t.pous]
            except Exception:
                pous = [u(ch.get_name()) for ch in safe_children(t)]
        tasks.append({
            "name": u(t.get_name()),
            "kind": u(getattr(t, "kind_of_task", "")),
            "priority": u(getattr(t, "priority", "")),
            "interval": u(getattr(t, "interval", "")),
            "pous": pous,
        })
    return {"ok": True, "task_config": u(tc.get_name()), "tasks": tasks}


def handle_manage_task_calls(params):
    proj = get_primary_project()
    if proj is None:
        return {"ok": False, "error": u"当前没有打开的工程"}
    task_name = u(params.get("task_name", "")).strip()
    op = u(params.get("operation", "")).strip().lower()
    pou_name = u(params.get("pou_name", "")).strip()
    new_pou_name = u(params.get("new_pou_name", "")).strip()
    index = params.get("index", None)

    tc = _find_task_config(proj)
    if tc is None:
        return {"ok": False, "error": u"未找到 Task Configuration 节点"}
    target_task = None
    for t in safe_children(tc):
        if u(t.get_name()) == task_name:
            target_task = t
            break
    if target_task is None:
        return {"ok": False, "error": u"未找到任务：" + task_name}
    if not hasattr(target_task, "pous"):
        return {"ok": False, "error": u"当前 CODESYS 版本任务对象不支持 pous 集合操作"}

    def _remove_pou_compat(task_obj, target_name):
        items = list(task_obj.pous)
        match_idx = None
        match_item = None
        for idx, it in enumerate(items):
            if u(it).lower() == target_name.lower():
                match_idx = idx
                match_item = it
                break
        if match_idx is None:
            return False, u"任务 '" + task_name + u"' 中不存在 POU：" + target_name

        # 依次尝试各种 CODESYS 版本的移除接口
        attempts = [
            lambda: task_obj.pous.remove(match_item),
            lambda: task_obj.pous.remove(target_name),
            lambda: task_obj.pous.remove(match_idx),
            lambda: task_obj.pous.remove_at(match_idx),
        ]
        for fn in attempts:
            try:
                fn()
            except Exception:
                pass
            cur = [u(x).lower() for x in task_obj.pous]
            if target_name.lower() not in cur:
                return True, u""
        # 兜底：del pous[idx]
        try:
            del task_obj.pous[match_idx]
            if target_name.lower() not in [u(x).lower() for x in task_obj.pous]:
                return True, u""
        except Exception:
            pass
        # 再兜底：从任务子节点中移除同名引用对象
        for ch in safe_children(task_obj):
            if u(ch.get_name()).lower() == target_name.lower():
                try:
                    ch.remove()
                except Exception:
                    pass
                if target_name.lower() not in [u(x).lower() for x in task_obj.pous]:
                    return True, u""
        return False, u"尝试移除任务调用 '" + target_name + u"' 后仍存在于列表中"

    if op == u"add":
        if not pou_name:
            return {"ok": False, "error": u"add 操作需要 pou_name"}
        if index is not None:
            target_task.pous.insert(int(index), pou_name)
        else:
            target_task.pous.add(pou_name)
    elif op == u"remove":
        if not pou_name:
            return {"ok": False, "error": u"remove 操作需要 pou_name"}
        ok_rem, err_rem = _remove_pou_compat(target_task, pou_name)
        if not ok_rem:
            return {"ok": False, "error": err_rem, "pous": [u(x) for x in target_task.pous]}
    elif op == u"replace":
        if not pou_name or not new_pou_name:
            return {"ok": False, "error": u"replace 操作需要 pou_name 和 new_pou_name"}
        try:
            target_task.pous.replace(pou_name, new_pou_name)
        except Exception:
            pass
        if new_pou_name.lower() not in [u(x).lower() for x in target_task.pous]:
            items = [u(x) for x in target_task.pous]
            pos = next((i for i, v in enumerate(items) if v.lower() == pou_name.lower()), None)
            if pos is not None:
                ok_rem, err_rem = _remove_pou_compat(target_task, pou_name)
                if not ok_rem:
                    return {"ok": False, "error": err_rem}
                target_task.pous.insert(pos, new_pou_name)
            else:
                return {"ok": False, "error": u"任务中未找到待替换 POU：" + pou_name}
    else:
        return {"ok": False, "error": u"不支持的 operation：" + op + u"（仅支持 add / remove / replace）"}

    updated_pous = [u(x) for x in target_task.pous]
    ide_log(u"[任务调度] %s (%s %s)" % (task_name, op, pou_name))
    return {"ok": True, "task_name": task_name, "pous": updated_pous}


def _collect_device_io(dev):
    mappings = []
    # 1. connectors -> host_parameters -> io_mapping（主流 CODESYS / 雷赛 / 汇川标准路径）
    if hasattr(dev, "connectors"):
        try:
            for conn in list(dev.connectors):
                if not hasattr(conn, "host_parameters"):
                    continue
                for hp in list(conn.host_parameters):
                    im = getattr(hp, "io_mapping", None)
                    if im is None:
                        continue
                    var_name = u(getattr(im, "variable", ""))
                    ch_name = u(getattr(hp, "name", ""))
                    iec_addr = u(getattr(im, "iec_address", "")) or u(getattr(im, "automatic_iec_address", ""))
                    mappings.append({
                        "channel": ch_name,
                        "variable": var_name,
                        "iec_address": iec_addr,
                        "param_id": u(getattr(hp, "id", "")),
                        "source": "connector",
                    })
        except Exception:
            pass
    # 2. device_parameters -> io_mapping（部分 CODESYS 设备驱动路径）
    if hasattr(dev, "device_parameters"):
        try:
            for dp in list(dev.device_parameters):
                im = getattr(dp, "io_mapping", None)
                if im is None:
                    continue
                mappings.append({
                    "channel": u(getattr(dp, "name", "")),
                    "variable": u(getattr(im, "variable", "")),
                    "iec_address": u(getattr(im, "iec_address", "")),
                    "param_id": u(getattr(dp, "id", "")),
                    "source": "device_parameter",
                })
        except Exception:
            pass
    return mappings


def _build_device_tree(node, include_empty_io=False):
    out = []
    for ch in safe_children(node):
        g = get_obj_guid(ch)
        is_dev = bool(getattr(ch, "is_device", False)) or g in (GUID_DEVICE, GUID_SOFTMOTION_AXIS)
        # 跳过 Plc Logic / Application 内部代码树，专注硬件设备与轴树
        if g == GUID_APP or u(ch.get_name()) in (u"Plc Logic", u"PLC 逻辑"):
            continue
        if is_dev or safe_children(ch):
            dev_info = {
                "name": u(ch.get_name()),
                "path": get_obj_path(ch),
                "type": get_obj_type_name(ch),
                "is_device": is_dev,
            }
            if is_dev and hasattr(ch, "get_device_identification"):
                try:
                    did = ch.get_device_identification()
                    dev_info["device_id"] = {
                        "type": u(getattr(did, "type", "")),
                        "id": u(getattr(did, "id", "")),
                        "version": u(getattr(did, "version", "")),
                    }
                except Exception:
                    pass
            if is_dev:
                ios = _collect_device_io(ch)
                if not include_empty_io:
                    ios = [m for m in ios if m.get("variable") or m.get("channel")]
                if ios:
                    dev_info["io_mappings"] = ios
            sub = _build_device_tree(ch, include_empty_io=include_empty_io)
            if sub:
                dev_info["children"] = sub
            if is_dev or sub:
                out.append(dev_info)
    return out


def handle_get_devices_io(params):
    proj = get_primary_project()
    if proj is None:
        return {"ok": False, "error": u"当前没有打开的工程"}
    target_dev = u(params.get("device_name", "")).strip()
    include_empty = bool(params.get("include_empty", True))
    if target_dev:
        d = resolve_object(proj, target_dev, prefer_device=True)
        return {
            "ok": True,
            "device": u(d.get_name()),
            "path": get_obj_path(d),
            "type": get_obj_type_name(d),
            "io_mappings": _collect_device_io(d),
        }
    return {
        "ok": True,
        "project_path": u(proj.path),
        "devices": _build_device_tree(proj, include_empty_io=include_empty),
    }


def handle_set_io_mapping(params):
    proj = get_primary_project()
    if proj is None:
        return {"ok": False, "error": u"当前没有打开的工程"}
    dev_name = u(params.get("device_name", "")).strip()
    channel = u(params.get("channel", "")).strip()
    variable = u(params.get("variable", "")).strip()
    if not dev_name or not channel:
        return {"ok": False, "error": u"必须提供 device_name 和 channel"}

    dev = resolve_object(proj, dev_name, prefer_device=True)
    found_im = None
    if hasattr(dev, "connectors"):
        for conn in list(dev.connectors):
            if not hasattr(conn, "host_parameters"):
                continue
            for hp in list(conn.host_parameters):
                if u(getattr(hp, "name", "")) == channel and getattr(hp, "io_mapping", None) is not None:
                    found_im = hp.io_mapping
                    break
            if found_im is not None:
                break
    if found_im is None and hasattr(dev, "device_parameters"):
        for dp in list(dev.device_parameters):
            if u(getattr(dp, "name", "")) == channel and getattr(dp, "io_mapping", None) is not None:
                found_im = dp.io_mapping
                break
    if found_im is None:
        return {"ok": False, "error": u"未在设备 '" + dev_name + u"' 下找到通道：" + channel}

    old_var = u(getattr(found_im, "variable", ""))
    found_im.variable = variable
    ide_log(u"[IO映射] %s.%s: %s -> %s" % (dev_name, channel, old_var, variable))
    return {
        "ok": True,
        "device": u(dev.get_name()),
        "channel": channel,
        "old_variable": old_var,
        "new_variable": u(getattr(found_im, "variable", "")),
    }


def handle_list_libraries(params):
    proj = get_primary_project()
    if proj is None:
        return {"ok": False, "error": u"当前没有打开的工程"}
    app = get_active_app(proj)
    search_root = app if app is not None else proj
    libman = None
    for obj in iter_subtree(search_root):
        if get_obj_guid(obj) == GUID_LIBMAN or getattr(obj, "is_libman", False):
            libman = obj
            break
    if libman is None:
        return {"ok": False, "error": u"未找到 Library Manager / 库管理器节点"}

    libs = []
    refs = []
    if hasattr(libman, "references"):
        try:
            refs = list(libman.references)
        except Exception:
            refs = []
    if not refs:
        refs = safe_children(libman)

    for ref in refs:
        entry = {
            "name": u(getattr(ref, "name", "")) or (u(ref.get_name()) if hasattr(ref, "get_name") else u(ref)),
            "namespace": u(getattr(ref, "namespace", "")),
            "is_placeholder": bool(getattr(ref, "is_placeholder", False)),
            "is_managed": bool(getattr(ref, "is_managed", False)),
            "default_resolution": u(getattr(ref, "default_resolution", "")),
            "effective_resolution": u(getattr(ref, "effective_resolution", "")),
            "title": u(getattr(ref, "title", "")),
            "version": u(getattr(ref, "version", "")),
            "company": u(getattr(ref, "company", "")),
        }
        libs.append(entry)
    return {
        "ok": True,
        "library_manager": u(libman.get_name()),
        "count": len(libs),
        "libraries": libs,
    }


def handle_search_code(params):
    """全工程代码搜索与变量交叉引用（定位精准行号、声明/实现区与上下文）。"""
    proj = get_primary_project()
    if proj is None:
        return {"ok": False, "error": u"当前没有打开的工程"}
    query = u(params.get("query", "")).strip()
    if not query:
        return {"ok": False, "error": u"query 不能为空"}
    use_regex = bool(params.get("regex", False))
    case_sensitive = bool(params.get("case_sensitive", False))
    max_results = int(params.get("max_results", 100))

    flags = 0 if case_sensitive else re.IGNORECASE
    pattern = re.compile(query if use_regex else re.escape(query), flags)

    app = get_active_app(proj)
    search_root = app if app is not None else proj
    hits = []
    scanned = 0

    for obj in iter_subtree(search_root):
        p = get_obj_path(obj, stop_at=app)
        if p.startswith(u"Task Configuration/") or get_obj_guid(obj) == GUID_TASK:
            continue
        has_d = bool(getattr(obj, "has_textual_declaration", False))
        has_i = bool(getattr(obj, "has_textual_implementation", False))
        if not (has_d or has_i):
            continue
        scanned += 1
        for sec_name, text in (
            (u"declaration", u(obj.textual_declaration.text) if has_d else u""),
            (u"implementation", u(obj.textual_implementation.text) if has_i else u""),
        ):
            if not text:
                continue
            for idx, line in enumerate(text.replace(u"\r\n", u"\n").split(u"\n"), 1):
                if pattern.search(line):
                    # 粗略判断是否赋值写入（变量在 := 或 => 左侧/右侧）
                    stripped = line.strip()
                    is_write = False
                    if u":=" in stripped:
                        lhs = stripped.split(u":=", 1)[0]
                        if pattern.search(lhs):
                            is_write = True
                    elif u"=>" in stripped:
                        rhs = stripped.split(u"=>", 1)[1]
                        if pattern.search(rhs):
                            is_write = True
                    hits.append({
                        "path": p,
                        "type": get_obj_type_name(obj),
                        "section": sec_name,
                        "line": idx,
                        "access": u"write" if is_write else u"read_or_decl",
                        "text": stripped[:180],
                    })
                    if len(hits) >= max_results:
                        return {
                            "ok": True,
                            "query": query,
                            "scanned_objects": scanned,
                            "truncated": True,
                            "hit_count": len(hits),
                            "hits": hits,
                        }

    return {
        "ok": True,
        "query": query,
        "scanned_objects": scanned,
        "truncated": False,
        "hit_count": len(hits),
        "hits": hits,
    }


def handle_export_all_texts(params):
    """一次性批量读取整个 Application 的所有文本对象（供双向镜像同步高速拉取，减少 IPC 往返）。"""
    proj = get_primary_project()
    if proj is None:
        return {"ok": False, "error": u"当前没有打开的工程"}
    app = get_active_app(proj)
    search_root = app if app is not None else proj
    items = []
    for obj in iter_subtree(search_root):
        p = get_obj_path(obj, stop_at=app)
        if not p or p.startswith(u"Task Configuration/") or get_obj_guid(obj) == GUID_TASK:
            continue
        has_d = bool(getattr(obj, "has_textual_declaration", False))
        has_i = bool(getattr(obj, "has_textual_implementation", False))
        if not (has_d or has_i):
            continue
        items.append({
            "name": u(obj.get_name()),
            "path": p,
            "type": get_obj_type_name(obj),
            "has_declaration": has_d,
            "has_implementation": has_i,
            "declaration": u(obj.textual_declaration.text) if has_d else u"",
            "implementation": u(obj.textual_implementation.text) if has_i else u"",
        })
    return {
        "ok": True,
        "project_path": u(proj.path),
        "active_application": u(app.get_name()) if app is not None else u"",
        "count": len(items),
        "objects": items,
    }


def handle_build(params):
    proj = get_primary_project()
    if proj is None:
        return {"ok": False, "error": u"当前没有打开的工程"}
    app = get_active_app(proj)
    if app is None:
        return {"ok": False, "error": u"当前工程未找到活跃 Application"}

    try:
        for _cat in system.get_message_categories():
            try:
                system.clear_messages(_cat)
            except Exception:
                pass
    except Exception:
        try:
            system.clear_messages()
        except Exception:
            pass

    if params.get("clean", False):
        try:
            app.clean()
        except Exception:
            pass

    app.build()

    errors = []
    warnings = []
    infos = []
    for cat in system.get_message_categories():
        try:
            desc = u(system.get_message_category_description(cat))
        except Exception:
            desc = u(cat)
        mobjs = system.get_message_objects(cat)
        if not mobjs:
            continue
        for mo in mobjs:
            sev = u(getattr(mo, "severity", ""))
            txt = u(getattr(mo, "text", ""))
            pos = u(getattr(mo, "position", "")) if hasattr(mo, "position") else u""
            entry = {"category": desc, "severity": sev, "text": txt}
            if pos:
                entry["position"] = pos
            sev_l = sev.lower()
            if "error" in sev_l or "fatal" in sev_l:
                errors.append(entry)
            elif "warning" in sev_l:
                warnings.append(entry)
            else:
                infos.append(entry)

    return {
        "ok": True,
        "build_succeeded": len(errors) == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings[:60],
        "summary_infos": infos[-12:],
    }


# =========================================================================================
# v2.1.0 增强工具：库仓库查询/工程库管理/库接口文档提取、硬件从站管理与设备/伺服轴参数读写
# =========================================================================================
def _find_libman(proj):
    app = get_active_app(proj)
    search_root = app if app is not None else proj
    for obj in iter_subtree(search_root):
        if get_obj_guid(obj) == GUID_LIBMAN or getattr(obj, "is_libman", False):
            return obj
    return None


def _version_sort_key(ver_str):
    nums = []
    for part in re.split(r"[^0-9]+", u(ver_str)):
        if part:
            try:
                nums.append(int(part))
            except Exception:
                nums.append(0)
    return tuple(nums)


def _iter_repo_libraries():
    """遍历本机全部库仓库，返回 (repo_name, managed_lib) 列表。"""
    out = []
    for repo in list(librarymanager.repositories):
        rname = u(getattr(repo, "name", "")) or u(getattr(repo, "root_folder", "")) or u(repo)
        try:
            libs = list(librarymanager.get_all_libraries(repo))
        except Exception:
            libs = []
        for lib in libs:
            out.append((rname, lib))
    return out


def _pick_repo_library(library_title, version="", company=""):
    """根据标题/显示名、可选版本与厂商，从本机库仓库选出最匹配且版本最新的 ManagedLib。"""
    q = u(library_title).strip()
    v_want = u(version).strip()
    c_want = u(company).strip().lower()
    if not q:
        return None

    # 优先精确匹配完整 displayname
    all_pairs = _iter_repo_libraries()
    exact_disp = [lib for _, lib in all_pairs if u(getattr(lib, "displayname", "")).lower() == q.lower()]
    if exact_disp:
        return exact_disp[-1]

    # 其次按 title / default_namespace 精确匹配，再降级子串匹配
    ql = q.lower().lstrip(u"#")
    cands = []
    for _, lib in all_pairs:
        t = u(getattr(lib, "title", "")).lower()
        ns = u(getattr(lib, "default_namespace", "")).lower()
        comp = u(getattr(lib, "company", "")).lower()
        ver = u(getattr(lib, "version", ""))
        if c_want and c_want not in comp:
            continue
        if v_want and ver != v_want:
            continue
        if t == ql or ns == ql:
            cands.append((2, _version_sort_key(ver), lib))
        elif ql in t or ql in u(getattr(lib, "displayname", "")).lower():
            cands.append((1, _version_sort_key(ver), lib))
    if not cands:
        return None
    cands.sort(key=lambda item: (item[0], item[1]))
    return cands[-1][2]


def handle_search_library_repo(params):
    query = u(params.get("query", "")).strip().lower()
    company = u(params.get("company", "")).strip().lower()
    max_results = int(params.get("max_results", 50))

    all_pairs = _iter_repo_libraries()
    matches = []
    for rname, lib in all_pairs:
        title = u(getattr(lib, "title", ""))
        ver = u(getattr(lib, "version", ""))
        comp = u(getattr(lib, "company", ""))
        disp = u(getattr(lib, "displayname", ""))
        ns = u(getattr(lib, "default_namespace", ""))
        if company and company not in comp.lower():
            continue
        if query:
            hay = (title + u" " + comp + u" " + disp + u" " + ns + u" " + ver).lower()
            if query not in hay:
                continue
        fp = u""
        try:
            fp = u(librarymanager.get_file_path(lib))
        except Exception:
            pass
        matches.append({
            "title": title,
            "version": ver,
            "company": comp,
            "default_namespace": ns,
            "displayname": disp,
            "repository": rname,
            "file_path": fp,
        })
        if len(matches) >= max_results:
            break

    return {
        "ok": True,
        "query": query,
        "total_in_repositories": len(all_pairs),
        "returned_count": len(matches),
        "truncated": len(matches) >= max_results,
        "libraries": matches,
    }


def handle_manage_library(params):
    proj = get_primary_project()
    if proj is None:
        return {"ok": False, "error": u"当前没有打开的工程"}
    libman = _find_libman(proj)
    if libman is None:
        return {"ok": False, "error": u"未找到 Library Manager / 库管理器节点"}

    op = u(params.get("operation", "")).strip().lower()
    lib_title = u(params.get("library_title", "")).strip()
    version = u(params.get("version", "")).strip()
    company = u(params.get("company", "")).strip()
    ph_name = u(params.get("placeholder_name", "")).strip().lstrip(u"#")

    def _find_ref(name_query):
        nq = u(name_query).strip().lower()
        nq_plain = nq.lstrip(u"#")
        refs = list(libman.references) if hasattr(libman, "references") else []
        for r in refs:
            rn = u(getattr(r, "name", "")).lower()
            pn = u(getattr(r, "placeholder_name", "")).lower()
            if rn == nq or rn.lstrip(u"#") == nq_plain or (pn and pn == nq_plain):
                return r
        for r in refs:
            rn = u(getattr(r, "name", "")).lower()
            eff = u(getattr(r, "effective_resolution", "")).lower()
            if nq_plain and (rn.startswith(nq_plain + u",") or eff.startswith(nq_plain + u",")):
                return r
        return None

    if op == u"add_library":
        if not lib_title:
            return {"ok": False, "error": u"add_library 需要提供 library_title"}
        lib_obj = _pick_repo_library(lib_title, version=version, company=company)
        if lib_obj is None:
            return {"ok": False, "error": u"未在本地库仓库找到匹配的库：" + lib_title + (u" " + version if version else u"")}
        libman.add_library(lib_obj)
        disp = u(getattr(lib_obj, "displayname", lib_title))
        ide_log(u"[库管理] 添加库: " + disp)
        return {
            "ok": True,
            "operation": op,
            "added": disp,
            "total_references": len(list(libman.references)),
        }

    if op == u"add_placeholder":
        if not ph_name:
            return {"ok": False, "error": u"add_placeholder 需要提供 placeholder_name"}
        target_q = lib_title or ph_name
        lib_obj = _pick_repo_library(target_q, version=version, company=company)
        if lib_obj is None:
            return {"ok": False, "error": u"未在本地库仓库找到用于默认解析的库：" + target_q}
        libman.add_placeholder(ph_name, lib_obj)
        disp = u(getattr(lib_obj, "displayname", target_q))
        ide_log(u"[库管理] 添加占位符 #%s -> %s" % (ph_name, disp))
        return {
            "ok": True,
            "operation": op,
            "placeholder": ph_name,
            "default_library": disp,
            "total_references": len(list(libman.references)),
        }

    if op in (u"set_redirection", u"clear_redirection"):
        target_ph = ph_name or lib_title.lstrip(u"#")
        if not target_ph:
            return {"ok": False, "error": op + u" 需要提供 placeholder_name"}
        ref = _find_ref(target_ph)
        if ref is None:
            return {"ok": False, "error": u"工程库管理器中未找到占位符：" + target_ph}
        if not getattr(ref, "is_placeholder", False):
            return {"ok": False, "error": u"目标引用不是占位符库：" + u(getattr(ref, "name", target_ph))}
        old_redir = u(ref.get_redirection()) if hasattr(ref, "get_redirection") else u""
        if op == u"clear_redirection":
            ref.set_redirection(u"")
            new_redir = u(ref.get_redirection()) if hasattr(ref, "get_redirection") else u""
            ide_log(u"[库管理] 清除占位符 #%s 重定向" % target_ph)
            return {
                "ok": True,
                "operation": op,
                "placeholder": u(getattr(ref, "name", target_ph)),
                "old_redirection": old_redir,
                "new_redirection": new_redir,
                "effective_resolution": u(getattr(ref, "effective_resolution", "")),
            }
        # set_redirection: 解析规范 displayname 字符串
        if not lib_title:
            return {"ok": False, "error": u"set_redirection 需要提供 library_title（及可选 version）"}
        lib_obj = _pick_repo_library(lib_title, version=version, company=company)
        fixed_str = u(getattr(lib_obj, "displayname", "")) if lib_obj is not None else lib_title
        try:
            ref.set_redirection(fixed_str)
        except Exception:
            if lib_obj is not None:
                ref.set_redirection(lib_obj)
            else:
                raise
        new_redir = u(ref.get_redirection()) if hasattr(ref, "get_redirection") else fixed_str
        ide_log(u"[库管理] 重定向 #%s: %s -> %s" % (target_ph, old_redir or u"(默认)", new_redir))
        return {
            "ok": True,
            "operation": op,
            "placeholder": u(getattr(ref, "name", target_ph)),
            "old_redirection": old_redir,
            "new_redirection": new_redir,
            "effective_resolution": u(getattr(ref, "effective_resolution", "")),
        }

    if op == u"remove":
        target_q = ph_name or lib_title
        if not target_q:
            return {"ok": False, "error": u"remove 需要提供 library_title 或 placeholder_name"}
        ref = _find_ref(target_q)
        if ref is None:
            return {"ok": False, "error": u"工程库管理器中未找到库引用：" + target_q}
        ref_name = u(getattr(ref, "name", ""))
        before_cnt = len(list(libman.references))
        removed = False
        last_err = None
        for fn in (
            lambda: libman.remove_library(ref_name),
            lambda: libman.remove_library(ref_name.lstrip(u"#")),
            lambda: libman.remove_library(ref),
            lambda: libman.references.remove(ref),
        ):
            try:
                fn()
                if len(list(libman.references)) < before_cnt:
                    removed = True
                    break
            except Exception as ex:
                last_err = ex
        if not removed:
            return {"ok": False, "error": u"移除库失败：" + ref_name + (u" (" + u(last_err) + u")" if last_err else u"")}
        ide_log(u"[库管理] 移除库: " + ref_name)
        return {
            "ok": True,
            "operation": op,
            "removed": ref_name,
            "total_references": len(list(libman.references)),
        }

    return {"ok": False, "error": u"不支持的 operation：" + op}


def handle_inspect_library(params):
    """
    零干扰后台打开指定库（primary=False），提取库元数据、依赖、完整符号树，
    并对明文库或支持 export_doc 的库提取完整 FB/Function/DUT 引脚声明与接口文档。
    """
    lib_query = u(params.get("library_title", "")).strip()
    version = u(params.get("version", "")).strip()
    company = u(params.get("company", "")).strip()
    sym_filter = u(params.get("symbol_filter", "")).strip().lower()
    export_path = u(params.get("export_path", "")).strip()
    max_symbols = int(params.get("max_symbols", 60))

    if not lib_query:
        return {"ok": False, "error": u"必须提供 library_title（库名、占位符名或 .library 绝对路径）"}

    file_path = u""
    lib_meta = {"title": lib_query, "version": version, "company": company, "default_namespace": u"", "dependencies": []}

    if os.path.isfile(lib_query):
        file_path = lib_query
    else:
        # 1. 若未指定 version，优先从当前工程已解析的有效版本中查找，确保与当前工程一致
        proj = get_primary_project()
        resolved_disp = u""
        if proj is not None and not version:
            libman = _find_libman(proj)
            if libman is not None and hasattr(libman, "references"):
                lq = lib_query.lower().lstrip(u"#")
                for ref in list(libman.references):
                    rn = u(getattr(ref, "name", "")).lower().lstrip(u"#")
                    eff = u(getattr(ref, "effective_resolution", ""))
                    if rn == lq or eff.lower().startswith(lq + u","):
                        resolved_disp = eff or u(getattr(ref, "name", ""))
                        break

        lib_obj = _pick_repo_library(resolved_disp, version="", company=company) if resolved_disp else None
        if lib_obj is None:
            lib_obj = _pick_repo_library(lib_query, version=version, company=company)
        if lib_obj is None:
            return {"ok": False, "error": u"未在工程及本地库仓库中找到库：" + lib_query}

        lib_meta["title"] = u(getattr(lib_obj, "title", lib_query))
        lib_meta["version"] = u(getattr(lib_obj, "version", ""))
        lib_meta["company"] = u(getattr(lib_obj, "company", ""))
        lib_meta["default_namespace"] = u(getattr(lib_obj, "default_namespace", ""))
        lib_meta["displayname"] = u(getattr(lib_obj, "displayname", ""))
        try:
            lib_meta["dependencies"] = [u(d) for d in list(getattr(lib_obj, "dependencies", []))]
        except Exception:
            pass
        try:
            file_path = u(librarymanager.get_file_path(lib_obj))
        except Exception as ex:
            return {"ok": False, "error": u"获取库磁盘路径失败：" + u(ex)}

    if not file_path or not os.path.exists(file_path):
        return {"ok": False, "error": u"库文件不存在：" + file_path}

    symbols = []
    matched_candidates = []
    total_non_folder = 0
    decl_available_count = 0
    project_info = {}
    doc_json_excerpt = u""

    lp = None
    try:
        lp = projects.open(file_path, primary=False)
        first_node = None

        def _walk_lib(parent_node, prefix):
            out_nodes = []
            for ch in safe_children(parent_node):
                nm = u(ch.get_name())
                cur_p = (prefix + u"/" + nm) if prefix else nm
                out_nodes.append((ch, nm, cur_p))
                out_nodes.extend(_walk_lib(ch, cur_p))
            return out_nodes

        all_lib_nodes = _walk_lib(lp, u"")
        if all_lib_nodes:
            first_node = all_lib_nodes[0][0]

        for n, nm, path_str in all_lib_nodes:
            g = get_obj_guid(n)
            if g == GUID_FOLDER:
                continue
            total_non_folder += 1
            has_d = bool(getattr(n, "has_textual_declaration", False))
            if has_d:
                decl_available_count += 1
            nm_l = nm.lower()
            p_l = path_str.lower()
            if sym_filter:
                if nm_l == sym_filter:
                    rank = 0
                elif nm_l.startswith(sym_filter):
                    rank = 1
                elif sym_filter in nm_l:
                    rank = 2
                elif sym_filter in p_l:
                    rank = 3
                else:
                    continue
            else:
                rank = 0
            depth = path_str.count(u"/")
            matched_candidates.append((rank, depth, nm_l, n, nm, path_str, has_d))

        matched_candidates.sort(key=lambda item: (item[0], item[1], item[2]))
        for _, _, _, n, nm, path_str, has_d in matched_candidates[:max_symbols]:
            entry = {
                "name": nm,
                "path": path_str,
                "type": get_obj_type_name(n),
                "has_declaration": has_d,
            }
            if has_d:
                try:
                    entry["declaration"] = u(n.textual_declaration.text)
                except Exception:
                    pass
            symbols.append(entry)

        # 尝试导出 ProjectInformation（跨明文与编译库通用）
        tmp_xml = os.path.join(IPC_ROOT, "_tmp_lib_info.xml")
        try:
            if first_node is not None:
                lp.export_xml([first_node], tmp_xml, recursive=False)
                if os.path.exists(tmp_xml):
                    with codecs.open(tmp_xml, "r", "utf-8") as xf:
                        xtxt = xf.read()
                    for m in re.finditer(r'<property\s+name="([^"]+)"[^>]*>([^<]*)</property>', xtxt):
                        project_info[u(m.group(1))] = u(m.group(2))
        except Exception:
            pass
        finally:
            try:
                if os.path.exists(tmp_xml):
                    os.remove(tmp_xml)
            except Exception:
                pass

        # 若支持 export_doc（如明文库或支持预编译上下文的版本），额外尝试提取
        if hasattr(lp, "export_doc") and decl_available_count > 0:
            try:
                ds = u(lp.export_doc())
                if ds:
                    doc_json_excerpt = ds[:4000]
            except Exception:
                pass
    finally:
        if lp is not None:
            try:
                lp.close()
            except Exception:
                pass

    is_compiled = file_path.lower().find(u".compiled-library") >= 0
    mode = u"full_declarations" if decl_available_count > 0 else u"compiled_symbol_index"
    note = (
        u"已读取完整 ST 接口声明（含 VAR_INPUT / VAR_OUTPUT 引脚）。"
        if decl_available_count > 0
        else u"该文件为已编译库（.compiled-library），CODESYS ScriptEngine 仅暴露完整符号目录树、分类路径、依赖与库元信息，不暴露加密源码声明体。"
    )

    result = {
        "ok": True,
        "library": lib_meta,
        "file_path": file_path,
        "is_compiled_library": is_compiled,
        "declaration_mode": mode,
        "note": note,
        "project_info": project_info,
        "total_symbols": total_non_folder,
        "declarations_count": decl_available_count,
        "returned_count": len(symbols),
        "truncated": len(symbols) >= max_symbols and total_non_folder > max_symbols,
        "symbols": symbols,
    }
    if doc_json_excerpt:
        result["doc_json_excerpt"] = doc_json_excerpt

    if export_path:
        parent_d = os.path.dirname(export_path)
        if parent_d and not os.path.exists(parent_d):
            os.makedirs(parent_d)
        if export_path.lower().endswith(u".md"):
            lines = [
                u"# %s (%s)" % (lib_meta.get("title", ""), lib_meta.get("version", "")),
                u"",
                u"- Company: %s" % lib_meta.get("company", ""),
                u"- Namespace: %s" % lib_meta.get("default_namespace", ""),
                u"- Mode: %s" % mode,
                u"- Total Symbols: %d" % total_non_folder,
                u"",
            ]
            for s in symbols:
                lines.append(u"## %s (`%s`)" % (s["name"], s["type"]))
                lines.append(u"- Path: `%s`" % s["path"])
                if s.get("declaration"):
                    lines.append(u"```iecst\n" + s["declaration"] + u"\n```")
                lines.append(u"")
            with codecs.open(export_path, "w", "utf-8") as ef:
                ef.write(u"\n".join(lines))
        else:
            atomic_write_json(export_path, result)
        result["exported_file"] = export_path

    return result


def handle_manage_devices(params):
    """硬件树管理：搜索本机设备库、按 DeviceID 往总线添加从站/伺服轴、更新设备版本或删除从站。"""
    op = u(params.get("operation", "")).strip().lower()

    if op == u"search_repo":
        query = u(params.get("query", "")).strip().lower()
        vendor = u(params.get("vendor", "")).strip().lower()
        max_results = int(params.get("max_results", 40))
        all_devs = list(device_repository.get_all_devices())
        matches = []
        for d in all_devs:
            di = getattr(d, "device_info", None)
            did = getattr(d, "device_id", None)
            nm = u(getattr(di, "name", ""))
            vnd = u(getattr(di, "vendor", ""))
            desc = u(getattr(di, "description", ""))
            order_no = u(getattr(di, "order_number", ""))
            def_inst = u(getattr(di, "default_instance_name", ""))
            d_type = u(getattr(did, "type", ""))
            d_id = u(getattr(did, "id", ""))
            d_ver = u(getattr(did, "version", ""))
            if vendor and vendor not in vnd.lower():
                continue
            if query:
                hay = (nm + u" " + vnd + u" " + desc + u" " + order_no + u" " + d_id + u" " + d_ver).lower()
                if query not in hay:
                    continue
            matches.append({
                "name": nm,
                "vendor": vnd,
                "description": desc[:140],
                "order_number": order_no,
                "default_instance_name": def_inst,
                "device_type": d_type,
                "device_id": d_id,
                "device_version": d_ver,
            })
            if len(matches) >= max_results:
                break
        return {
            "ok": True,
            "operation": op,
            "total_in_repository": len(all_devs),
            "returned_count": len(matches),
            "truncated": len(matches) >= max_results,
            "devices": matches,
        }

    proj = get_primary_project()
    if proj is None:
        return {"ok": False, "error": u"当前没有打开的工程"}

    if op == u"add":
        parent_str = u(params.get("parent_device", "")).strip()
        inst_name = u(params.get("name", "")).strip()
        raw_type = params.get("device_type", None)
        dev_id = u(params.get("device_id", "")).strip()
        dev_ver = u(params.get("device_version", "")).strip()
        idx = params.get("index", None)
        if not parent_str or not inst_name or raw_type is None or not dev_id:
            return {"ok": False, "error": u"add 操作必须提供 parent_device、name、device_type 和 device_id"}
        try:
            dev_type = int(raw_type)
        except Exception:
            dev_type = raw_type

        parent_dev = resolve_object(proj, parent_str, prefer_device=True)
        if idx is not None and hasattr(parent_dev, "insert"):
            parent_dev.insert(inst_name, int(idx), dev_type, dev_id, dev_ver)
        else:
            parent_dev.add(inst_name, dev_type, dev_id, dev_ver)

        # add/insert 返回 None，需从父设备子节点重新定位新节点
        created = None
        for ch in safe_children(parent_dev):
            if u(ch.get_name()) == inst_name:
                created = ch
                break
        if created is None:
            found = list(parent_dev.find(inst_name, False))
            if found:
                created = found[0]
        if created is None:
            return {"ok": False, "error": u"已执行添加，但未能在父节点下定位新设备：" + inst_name}

        new_path = get_obj_path(created)
        ide_log(u"[硬件树] 新增设备: " + new_path)
        res_did = {}
        if hasattr(created, "get_device_identification"):
            try:
                cd = created.get_device_identification()
                res_did = {"type": u(cd.type), "id": u(cd.id), "version": u(cd.version)}
            except Exception:
                pass
        return {
            "ok": True,
            "operation": op,
            "name": u(created.get_name()),
            "path": new_path,
            "type": get_obj_type_name(created),
            "device_identification": res_did,
        }

    if op == u"update":
        target_str = u(params.get("target_device", "")).strip()
        raw_type = params.get("device_type", None)
        dev_id = u(params.get("device_id", "")).strip()
        dev_ver = u(params.get("device_version", "")).strip()
        if not target_str or raw_type is None or not dev_id or not dev_ver:
            return {"ok": False, "error": u"update 操作必须提供 target_device、device_type、device_id 和 device_version"}
        try:
            dev_type = int(raw_type)
        except Exception:
            dev_type = raw_type
        dev = resolve_object(proj, target_str, prefer_device=True)
        old_did = {}
        if hasattr(dev, "get_device_identification"):
            try:
                od = dev.get_device_identification()
                old_did = {"type": u(od.type), "id": u(od.id), "version": u(od.version)}
            except Exception:
                pass
        p_str = get_obj_path(dev)
        if (
            old_did
            and old_did.get("type") == u(dev_type)
            and old_did.get("id") == dev_id
            and old_did.get("version") == dev_ver
        ):
            return {
                "ok": True,
                "operation": op,
                "skipped": True,
                "message": u"目标设备当前已是指定版本，无需重复更新",
                "path": p_str,
                "old_device_identification": old_did,
                "new_device_identification": old_did,
            }
        try:
            dev.update(dev_type, dev_id, dev_ver)
        except Exception as ex:
            return {
                "ok": False,
                "operation": op,
                "path": p_str,
                "error": u"当前 OEM/设备不支持脚本原地 dev.update（建议改用 remove 后重新 add，或在 IDE 中右键更新设备）：" + u(ex),
            }
        new_did = {}
        if hasattr(dev, "get_device_identification"):
            try:
                nd = dev.get_device_identification()
                new_did = {"type": u(nd.type), "id": u(nd.id), "version": u(nd.version)}
            except Exception:
                pass
        ide_log(u"[硬件树] 更新设备版本: " + p_str)
        return {
            "ok": True,
            "operation": op,
            "path": p_str,
            "old_device_identification": old_did,
            "new_device_identification": new_did,
        }

    if op == u"remove":
        target_str = u(params.get("target_device", "")).strip()
        if not target_str:
            return {"ok": False, "error": u"remove 操作必须提供 target_device"}
        dev = resolve_object(proj, target_str, prefer_device=True)
        # 安全保护：禁止误删挂有 Application 的顶层主控制器 Device
        has_app_child = any(get_obj_guid(n) == GUID_APP for n in iter_subtree(dev))
        if has_app_child:
            return {"ok": False, "error": u"安全拒绝：禁止删除包含 Application 逻辑树的顶层主控制器节点 '" + get_obj_path(dev) + u"'"}
        p_str = get_obj_path(dev)
        dev.remove()
        ide_log(u"[硬件树] 删除设备: " + p_str)
        return {"ok": True, "operation": op, "deleted_path": p_str}

    return {"ok": False, "error": u"不支持的 operation：" + op + u"（仅支持 search_repo / add / update / remove）"}


def _iter_all_device_params(dev):
    """返回设备的所有参数项列表：(source, param_obj)。"""
    items = []
    if hasattr(dev, "device_parameters"):
        try:
            for dp in list(dev.device_parameters):
                items.append(("device_parameter", dp))
        except Exception:
            pass
    if hasattr(dev, "connectors"):
        try:
            for conn in list(dev.connectors):
                if not hasattr(conn, "host_parameters"):
                    continue
                for hp in list(conn.host_parameters):
                    items.append(("connector_host", hp))
        except Exception:
            pass
    return items


def handle_device_parameters(params):
    """读取或批量修改指定硬件设备 / EtherCAT 从站 / SoftMotion 伺服轴的参数。"""
    proj = get_primary_project()
    if proj is None:
        return {"ok": False, "error": u"当前没有打开的工程"}
    dev_name = u(params.get("device_name", "")).strip()
    if not dev_name:
        return {"ok": False, "error": u"必须提供 device_name"}
    op = u(params.get("operation", "read")).strip().lower()

    dev = resolve_object(proj, dev_name, prefer_device=True)
    dev_path = get_obj_path(dev)
    all_params = _iter_all_device_params(dev)

    if op == u"read":
        query = u(params.get("query", "")).strip().lower()
        max_results = int(params.get("max_results", 80))
        out = []
        for src, po in all_params:
            pid = u(getattr(po, "id", ""))
            pnm = u(getattr(po, "name", ""))
            pval = u(getattr(po, "value", ""))
            pdesc = u(getattr(po, "description", ""))
            if query:
                hay = (pid + u" " + pnm + u" " + pdesc).lower()
                if query not in hay:
                    continue
            entry = {
                "id": pid,
                "name": pnm,
                "value": pval,
                "source": src,
            }
            if pdesc:
                entry["description"] = pdesc[:120]
            im = getattr(po, "io_mapping", None)
            if im is not None:
                v = u(getattr(im, "variable", ""))
                if v:
                    entry["io_variable"] = v
            out.append(entry)
            if len(out) >= max_results:
                break
        return {
            "ok": True,
            "operation": "read",
            "device": u(dev.get_name()),
            "path": dev_path,
            "type": get_obj_type_name(dev),
            "total_parameters": len(all_params),
            "returned_count": len(out),
            "truncated": len(out) >= max_results and len(all_params) > max_results,
            "parameters": out,
        }

    if op == u"write":
        updates = params.get("updates") or []
        if not updates or not isinstance(updates, list):
            return {"ok": False, "error": u"write 操作必须提供非空的 updates 列表（每项含 param_id 或 name，以及 value）"}
        results = []
        ok_count = 0
        for item in updates:
            want_id = u(item.get("param_id", "")).strip()
            want_name = u(item.get("name", "")).strip()
            new_val = u(item.get("value", ""))
            target_po = None
            if want_id:
                for _, po in all_params:
                    if u(getattr(po, "id", "")) == want_id:
                        target_po = po
                        break
            if target_po is None and want_name:
                for _, po in all_params:
                    if u(getattr(po, "name", "")) == want_name:
                        target_po = po
                        break
            if target_po is None:
                results.append({
                    "ok": False,
                    "param_id": want_id,
                    "name": want_name,
                    "error": u"未找到匹配参数",
                })
                continue
            old_val = u(getattr(target_po, "value", ""))
            try:
                target_po.value = new_val
                readback = u(getattr(target_po, "value", ""))
                ok_count += 1
                results.append({
                    "ok": True,
                    "param_id": u(getattr(target_po, "id", "")),
                    "name": u(getattr(target_po, "name", "")),
                    "old_value": old_val,
                    "requested_value": new_val,
                    "new_value": readback,
                })
            except Exception as ex:
                results.append({
                    "ok": False,
                    "param_id": u(getattr(target_po, "id", "")),
                    "name": u(getattr(target_po, "name", "")),
                    "old_value": old_val,
                    "error": u(ex),
                })
        ide_log(u"[设备参数] %s 修改 %d/%d 项" % (dev_path, ok_count, len(updates)))
        return {
            "ok": ok_count == len(updates),
            "operation": "write",
            "device": u(dev.get_name()),
            "path": dev_path,
            "updated_count": ok_count,
            "total_requested": len(updates),
            "results": results,
        }

    return {"ok": False, "error": u"不支持的 operation：" + op + u"（仅支持 read / write）"}


HANDLERS = {
    "ping": handle_ping,
    "open_project": handle_open_project,
    "save_project": handle_save_project,
    "close_project": handle_close_project,
    "get_tree": handle_get_tree,
    "read_object": handle_read_object,
    "write_object": handle_write_object,
    "replace_text": handle_replace_text,
    "create_object": handle_create_object,
    "delete_object": handle_delete_object,
    "rename_object": handle_rename_object,
    "import_xml": handle_import_xml,
    "export_xml": handle_export_xml,
    "list_tasks": handle_list_tasks,
    "manage_task_calls": handle_manage_task_calls,
    "get_devices_io": handle_get_devices_io,
    "set_io_mapping": handle_set_io_mapping,
    "list_libraries": handle_list_libraries,
    "search_library_repo": handle_search_library_repo,
    "manage_library": handle_manage_library,
    "inspect_library": handle_inspect_library,
    "manage_devices": handle_manage_devices,
    "device_parameters": handle_device_parameters,
    "search_code": handle_search_code,
    "export_all_texts": handle_export_all_texts,
    "build": handle_build,
}


def write_heartbeat():
    proj = get_primary_project()
    app = get_active_app(proj)
    atomic_write_json(
        HEARTBEAT_FILE,
        {
            "pid": MY_PID,
            "ide_name": u(IDE_PROC_NAME),
            "ide_exe": u(IDE_EXE_PATH),
            "python_version": u(sys.version),
            "timestamp": time.time(),
            "ui_present": bool(getattr(system, "ui_present", False)),
            "project_path": u(proj.path) if proj is not None else u"",
            "project_dirty": bool(getattr(proj, "dirty", False)) if proj is not None else False,
            "active_application": u(app.get_name()) if app is not None else u"",
        },
    )


def poll_once():
    try:
        files = sorted([fn for fn in os.listdir(CMD_DIR) if fn.endswith(".json")])
    except Exception:
        return False

    for fn in files:
        fpath = os.path.join(CMD_DIR, fn)
        try:
            with codecs.open(fpath, "r", "utf-8") as f:
                req = json.loads(f.read())
            try:
                os.remove(fpath)
            except Exception:
                pass
        except Exception:
            continue

        req_id = u(req.get("id", fn[:-5]))
        action = u(req.get("action", ""))
        params = req.get("params") or {}

        if action == u"shutdown":
            exit_ide = bool(params.get("exit_ide", False))
            atomic_write_json(
                os.path.join(RES_DIR, req_id + ".json"),
                {"ok": True, "message": u"CODESYS MCP Watcher 已停止", "exit_ide": exit_ide},
            )
            if exit_ide:
                try:
                    p0 = get_primary_project()
                    if p0 is not None:
                        p0.close()
                except Exception:
                    pass
                try:
                    if os.path.exists(HEARTBEAT_FILE):
                        os.remove(HEARTBEAT_FILE)
                except Exception:
                    pass
                try:
                    system.exit()
                except Exception:
                    pass
            return True

        handler = HANDLERS.get(action)
        if handler is None:
            res = {"ok": False, "error": u"不支持的操作：" + action}
        else:
            try:
                res = handler(params)
            except Exception as ex:
                clr_msg = u""
                if hasattr(ex, "clsException"):
                    try:
                        clr_msg = u(ex.clsException.Message)
                    except Exception:
                        pass
                res = {
                    "ok": False,
                    "error": u(ex) + (u" | " + clr_msg if clr_msg else u""),
                    "traceback": u(traceback.format_exc()),
                }

        # 先刷心跳再写回包，避免长耗时操作（open/build）后客户端误判超时
        try:
            write_heartbeat()
        except Exception:
            pass
        atomic_write_json(os.path.join(RES_DIR, req_id + ".json"), res)
    return False


def start_watcher():
    """
    可见 UI 模式下使用 WinForms.Timer 无感常驻（0.01s 返回不锁定界面）；
    无 UI (--noUI) 模式下自动回退为安全事件循环。
    """
    if getattr(system, "ui_present", True):
        try:
            import clr
            clr.AddReference("System.Windows.Forms")
            from System import AppDomain
            from System.Windows.Forms import Timer

            # 停掉可能存在的旧版 Watcher（含早期 LEADSYS_MCP_TIMER 与新版 CODESYS_MCP_TIMER）
            for key in ("CODESYS_MCP_TIMER", "LEADSYS_MCP_TIMER"):
                old_t = AppDomain.CurrentDomain.GetData(key)
                if old_t is not None:
                    try:
                        old_t.Stop()
                        old_t.Dispose()
                    except Exception:
                        pass
                    AppDomain.CurrentDomain.SetData(key, None)

            state = {"busy": False, "last_hb": 0.0}
            timer = Timer()
            timer.Interval = 150

            def on_tick(sender, args):
                if state["busy"]:
                    return
                state["busy"] = True
                try:
                    now = time.time()
                    if now - state["last_hb"] >= 1.0:
                        try:
                            write_heartbeat()
                        except Exception:
                            pass
                        state["last_hb"] = now

                    should_stop = poll_once()
                    if should_stop:
                        timer.Stop()
                        AppDomain.CurrentDomain.SetData("CODESYS_MCP_TIMER", None)
                        try:
                            if os.path.exists(HEARTBEAT_FILE):
                                os.remove(HEARTBEAT_FILE)
                        except Exception:
                            pass
                        ide_log(u"Watcher 已安全退出。")
                except Exception as tick_ex:
                    try:
                        with codecs.open(os.path.join(IPC_ROOT, "watcher_error.log"), "a", "utf-8") as ef:
                            ef.write(u"\n[%s] on_tick error: %s\n%s\n" % (u(time.time()), u(tick_ex), u(traceback.format_exc())))
                    except Exception:
                        pass
                finally:
                    state["busy"] = False

            timer.Tick += on_tick
            AppDomain.CurrentDomain.SetData("CODESYS_MCP_TIMER", timer)
            AppDomain.CurrentDomain.SetData("CODESYS_MCP_CALLBACK", on_tick)
            write_heartbeat()
            timer.Start()
            ide_log(u"通用无感常驻 Watcher 已挂载成功（%s | Py %s | 界面完全不锁定）。" % (u(IDE_PROC_NAME), u(sys.version.split()[0])))
            return
        except Exception:
            pass

    # 兜底：无 UI 模式或 WinForms 不可用时使用阻塞循环
    write_heartbeat()
    last_hb = time.time()
    while not getattr(system, "aborting", False):
        now = time.time()
        if now - last_hb >= 1.0:
            try:
                write_heartbeat()
            except Exception:
                pass
            last_hb = now
        if poll_once():
            break
        try:
            system.delay(100)
        except Exception:
            time.sleep(0.1)


start_watcher()
