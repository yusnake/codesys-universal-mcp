#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
通用 CODESYS 双向 .st 源码镜像同步与 Git Diff 引擎
核心工作流：
  1. pull：从当前打开的 CODESYS / OEM 工程一次性拉取全部文本对象到本地 src_mirror/*.st，
           自动初始化本地 Git 仓库，随时查看你在 IDE 中手改的红绿 Diff！
  2. push：检测本地 src_mirror/*.st 相对上次同步的增量修改/新增/删除，一键推回 CODESYS 工程
           （配合 Antigravity / VS Code 先编辑 .st 文件看原生红绿 Diff，再 push 回 CODESYS 编译！）
  3. diff：输出当前 src_mirror 的 Git 状态（M/A/D）与逐行 Unified Diff。

命令行用法：
  python codesys_sync.py pull [--commit "说明"]
  python codesys_sync.py push [--target "04_PRG/PRG_AutoMain/A04_自动流程"] [--build] [--save]
  python codesys_sync.py diff [--pull-first] [--target "..."]
"""

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

IMPL_MARKER = "// ==================== IMPLEMENTATION ===================="
META_FILENAME = ".codesys_mirror.json"


def get_ipc_dirs() -> tuple[Path, Path, Path]:
    root = Path(
        os.environ.get(
            "CODESYS_MCP_IPC_DIR",
            os.path.join(os.environ.get("LOCALAPPDATA", str(Path.home())), "CodesysMCP"),
        )
    )
    cmd_dir = root / "commands"
    res_dir = root / "results"
    hb_file = root / "heartbeat.json"
    cmd_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)
    return cmd_dir, res_dir, hb_file


def read_heartbeat() -> dict | None:
    _, _, hb_file = get_ipc_dirs()
    if not hb_file.exists():
        return None
    try:
        data = json.loads(hb_file.read_text(encoding="utf-8"))
        age = time.time() - float(data.get("timestamp", 0))
        data["age_seconds"] = round(age, 2)
        data["alive"] = age < 15.0
        return data
    except Exception:
        return None


def _inspect_and_handle_ide_dialogs(target_pid: int, dismissed: list[str], blocking: list[str]) -> None:
    """
    仅在 open_project 执行期间检查目标 IDE 进程是否弹出 Win32 (#32770) 模态对话框：
    - 若为纯信息通知框（仅有 1 个按钮且文字为 确定/OK/关闭/Close），记录全文并点击该按钮以防卡死；
    - 若为多按钮决策框（如 是/否/升级确认），绝不自动点击，仅记录文本用于清晰提示工程师。
    """
    if os.name != "nt" or not target_pid:
        return
    try:
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        BM_CLICK = 0x00F5
        OK_LABELS = {"确定", "ok", "关闭", "close", "&ok", "确定(&o)"}

        def _enum_cb(hwnd, _):
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value != target_pid or not user32.IsWindowVisible(hwnd):
                return True
            cbuf = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(hwnd, cbuf, 128)
            if cbuf.value != "#32770":
                return True

            buttons: list[tuple[int, str]] = []
            texts: list[str] = []

            def _child_cb(chwnd, __):
                cc = ctypes.create_unicode_buffer(128)
                ct = ctypes.create_unicode_buffer(1024)
                user32.GetClassNameW(chwnd, cc, 128)
                user32.GetWindowTextW(chwnd, ct, 1024)
                txt = ct.value.strip()
                if cc.value.lower() == "button" and user32.IsWindowVisible(chwnd):
                    buttons.append((chwnd, txt))
                elif txt:
                    texts.append(txt)
                return True

            user32.EnumChildWindows(hwnd, WNDENUMPROC(_child_cb), 0)
            msg = " | ".join(texts) or "(无文本提示框)"
            if len(buttons) == 1 and buttons[0][1].lower() in OK_LABELS:
                if msg not in dismissed:
                    dismissed.append(msg)
                user32.SendMessageW(buttons[0][0], BM_CLICK, 0, 0)
            elif len(buttons) > 1:
                desc = f"{msg} [按钮: {', '.join(b[1] for b in buttons)}]"
                if desc not in blocking:
                    blocking.append(desc)
            return True

        user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
    except Exception:
        pass


def send_ipc(
    action: str,
    params: dict | None = None,
    timeout: float = 45.0,
    handle_ok_dialogs: bool = False,
) -> dict:
    cmd_dir, res_dir, _ = get_ipc_dirs()
    hb = read_heartbeat()
    if not hb or not hb.get("alive"):
        return {
            "ok": False,
            "error": (
                "CODESYS MCP Watcher 未连接或心跳超时。"
                "请先调用 codesys_start_ide 启动 IDE，或在已打开的 CODESYS/OEM IDE 中点击："
                "工具 -> 脚本 -> 执行脚本 -> watcher.py"
            ),
        }

    ide_pid = int(hb.get("pid") or 0)
    req_id = f"{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}"
    payload = {"id": req_id, "action": action, "params": params or {}, "created_at": time.time()}
    tmp = cmd_dir / f"{req_id}.tmp"
    final = cmd_dir / f"{req_id}.json"
    res = res_dir / f"{req_id}.json"
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, final)

    dismissed_dialogs: list[str] = []
    blocking_dialogs: list[str] = []
    last_dialog_chk = 0.0

    deadline = time.time() + timeout
    while time.time() < deadline:
        if res.exists():
            try:
                data = json.loads(res.read_text(encoding="utf-8"))
                try:
                    res.unlink()
                except OSError:
                    pass
                if dismissed_dialogs:
                    data["dialogs"] = dismissed_dialogs
                return data
            except (json.JSONDecodeError, PermissionError):
                time.sleep(0.05)
                continue
        if handle_ok_dialogs and ide_pid and (time.time() - last_dialog_chk >= 0.6):
            last_dialog_chk = time.time()
            _inspect_and_handle_ide_dialogs(ide_pid, dismissed_dialogs, blocking_dialogs)
        time.sleep(0.06)

    try:
        if final.exists():
            final.unlink()
    except OSError:
        pass
    err_msg = f"等待 CODESYS 执行 '{action}' 超时（>{timeout}s）。"
    if blocking_dialogs:
        err_msg += " 检测到需要人工决策的弹窗：" + " ; ".join(blocking_dialogs)
    return {"ok": False, "error": err_msg, "dialogs": dismissed_dialogs, "blocking_dialogs": blocking_dialogs}


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def format_st(obj_data: dict) -> str:
    decl = (obj_data.get("declaration") or "").replace("\r\n", "\n").rstrip()
    impl = (obj_data.get("implementation") or "").replace("\r\n", "\n").rstrip()
    has_decl = bool(obj_data.get("has_declaration"))
    has_impl = bool(obj_data.get("has_implementation"))
    if has_decl and has_impl:
        return f"{decl}\n\n{IMPL_MARKER}\n{impl}\n"
    if has_decl:
        return f"{decl}\n"
    return f"{impl}\n"


def parse_st(text: str, meta_entry: dict | None = None) -> tuple[str | None, str | None]:
    """将本地 .st 文本解析为 (declaration, implementation)。"""
    norm = text.replace("\r\n", "\n")
    if IMPL_MARKER in norm:
        parts = norm.split(IMPL_MARKER, 1)
        return parts[0].strip(), parts[1].lstrip("\n").rstrip()

    if meta_entry:
        has_d = bool(meta_entry.get("has_declaration"))
        has_i = bool(meta_entry.get("has_implementation"))
        if has_d and not has_i:
            return norm.rstrip(), None
        if has_i and not has_d:
            return None, norm.rstrip()

    # 启发式识别新文件：带 VAR_GLOBAL / TYPE / PROGRAM / FUNCTION_BLOCK / FUNCTION 头
    head = norm.lstrip()
    if re.match(r"^(//[^\n]*\n|\s|\{[^\}]*\})*(VAR_GLOBAL|TYPE)\b", head, re.IGNORECASE):
        return norm.rstrip(), None
    # 若包含 PROGRAM/FUNCTION_BLOCK/FUNCTION 但未写 IMPL_MARKER，则按最后一个 END_VAR 切分
    if re.match(r"^(//[^\n]*\n|\s|\{[^\}]*\})*(PROGRAM|FUNCTION_BLOCK|FUNCTION|METHOD|PROPERTY)\b", head, re.IGNORECASE):
        matches = list(re.finditer(r"(?mi)^\s*END_VAR\s*$", norm))
        if matches:
            split_pos = matches[-1].end()
            return norm[:split_pos].rstrip(), norm[split_pos:].lstrip("\n").rstrip()
        return norm.rstrip(), ""
    # 默认视为 Action（纯实现区）
    return None, norm.rstrip()


def infer_create_spec(rel_path: str, text: str) -> dict:
    """当本地 src_mirror 新增了一个工程中尚不存在的 .st 文件时，自动推断创建类型。"""
    norm = text.replace("\r\n", "\n")
    segs = rel_path.split("/")
    name = segs[-1]
    parent = "/".join(segs[:-1])
    decl, impl = parse_st(norm, None)
    head = (decl or "").lstrip()

    if re.search(r"(?mi)^\s*VAR_GLOBAL\b", head):
        return {"kind": "GVL", "parent": parent, "name": name, "declaration": decl}
    if re.search(r"(?mi)^\s*TYPE\b", head):
        dut_type = "Structure"
        if re.search(r"(?mi)^\s*TYPE\s+\S+\s*:\s*\(", head):
            dut_type = "Enumeration"
        elif re.search(r"(?mi)^\s*UNION\b", head):
            dut_type = "Union"
        return {"kind": "DUT", "dut_type": dut_type, "parent": parent, "name": name, "declaration": decl}
    m_fn = re.search(r"(?mi)^\s*FUNCTION\s+\S+\s*:\s*(\S+)", head)
    if m_fn:
        return {
            "kind": "POU", "pou_type": "Function", "return_type": m_fn.group(1),
            "parent": parent, "name": name, "declaration": decl, "implementation": impl or "",
        }
    if re.search(r"(?mi)^\s*FUNCTION_BLOCK\b", head):
        return {
            "kind": "POU", "pou_type": "FunctionBlock",
            "parent": parent, "name": name, "declaration": decl, "implementation": impl or "",
        }
    if re.search(r"(?mi)^\s*PROGRAM\b", head):
        return {
            "kind": "POU", "pou_type": "Program",
            "parent": parent, "name": name, "declaration": decl, "implementation": impl or "",
        }
    return {"kind": "Action", "parent": parent, "name": name, "implementation": impl if impl is not None else norm}


def resolve_mirror_dir(project_path: str = "", mirror_override: str = "") -> Path:
    if mirror_override:
        return Path(mirror_override)
    if not project_path:
        hb = read_heartbeat()
        project_path = (hb or {}).get("project_path", "")
    if not project_path:
        raise RuntimeError("当前没有打开的 CODESYS 工程，且未指定 mirror_dir。")
    return Path(project_path).parent / "src_mirror"


def run_git(mirror_dir: Path, args: list[str]) -> tuple[int, str]:
    r = subprocess.run(
        ["git", *args],
        cwd=str(mirror_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()


def ensure_git_repo(mirror_dir: Path) -> bool:
    mirror_dir.mkdir(parents=True, exist_ok=True)
    gitignore = mirror_dir / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text(f"{META_FILENAME}\n*.tmp\n", encoding="utf-8")
    if not (mirror_dir / ".git" / "HEAD").is_file():
        rc, _ = run_git(mirror_dir, ["init"])
        if rc != 0:
            return False
        run_git(mirror_dir, ["config", "user.name", "CODESYS-Engineer"])
        run_git(mirror_dir, ["config", "user.email", "plc@local.dev"])
    run_git(mirror_dir, ["config", "core.quotepath", "false"])
    return True


def load_meta(mirror_dir: Path) -> dict:
    mf = mirror_dir / META_FILENAME
    if not mf.exists():
        return {"project_path": "", "objects": {}}
    try:
        return json.loads(mf.read_text(encoding="utf-8"))
    except Exception:
        return {"project_path": "", "objects": {}}


def save_meta(mirror_dir: Path, meta: dict) -> None:
    mf = mirror_dir / META_FILENAME
    mf.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def sync_single_to_mirror(mirror_dir: Path, obj_data: dict) -> Path | None:
    """将单个对象的最新内容同步写入 src_mirror 并更新 meta。"""
    if not mirror_dir.exists():
        return None
    obj_path = (obj_data.get("path") or "").replace("\\", "/").strip("/")
    if not obj_path or not (obj_data.get("has_declaration") or obj_data.get("has_implementation")):
        return None
    st_file = mirror_dir / Path(*obj_path.split("/")).with_suffix(".st")
    st_file.parent.mkdir(parents=True, exist_ok=True)
    content = format_st(obj_data)
    st_file.write_text(content, encoding="utf-8")

    meta = load_meta(mirror_dir)
    meta.setdefault("objects", {})[obj_path] = {
        "type": obj_data.get("type", ""),
        "has_declaration": bool(obj_data.get("has_declaration")),
        "has_implementation": bool(obj_data.get("has_implementation")),
        "sha256": sha256_text(content),
    }
    save_meta(mirror_dir, meta)
    return st_file


def remove_single_from_mirror(mirror_dir: Path, deleted_path: str) -> None:
    if not mirror_dir.exists():
        return
    del_path = deleted_path.replace("\\", "/").strip("/")
    if not del_path:
        return
    st_file = mirror_dir / Path(*del_path.split("/")).with_suffix(".st")
    if st_file.exists():
        st_file.unlink()
    folder_dir = mirror_dir / Path(*del_path.split("/"))
    if folder_dir.is_dir():
        shutil.rmtree(folder_dir, ignore_errors=True)
    meta = load_meta(mirror_dir)
    objs = meta.get("objects", {})
    for k in list(objs.keys()):
        if k == del_path or k.startswith(del_path + "/"):
            objs.pop(k, None)
    save_meta(mirror_dir, meta)


def pull_from_ide(mirror_override: str = "", commit_message: str = "") -> dict:
    """一次性高速拉取当前打开工程的全部文本对象到 src_mirror/ 并返回 Git 状态。"""
    exp = send_ipc("export_all_texts", {}, timeout=60.0)
    if not exp.get("ok"):
        return exp

    project_path = exp.get("project_path", "")
    mirror_dir = resolve_mirror_dir(project_path, mirror_override)
    ensure_git_repo(mirror_dir)

    meta = {"project_path": project_path, "synced_at": time.time(), "objects": {}}
    expected_files: set[Path] = set()
    changed_files: list[str] = []

    for obj in exp.get("objects", []):
        obj_path = (obj.get("path") or "").replace("\\", "/").strip("/")
        if not obj_path:
            continue
        st_file = mirror_dir / Path(*obj_path.split("/")).with_suffix(".st")
        st_file.parent.mkdir(parents=True, exist_ok=True)
        content = format_st(obj)
        if not st_file.exists() or st_file.read_text(encoding="utf-8", errors="ignore") != content:
            st_file.write_text(content, encoding="utf-8")
            changed_files.append(obj_path)
        expected_files.add(st_file.resolve())
        meta["objects"][obj_path] = {
            "type": obj.get("type", ""),
            "has_declaration": bool(obj.get("has_declaration")),
            "has_implementation": bool(obj.get("has_implementation")),
            "sha256": sha256_text(content),
        }

    # 清理工程中已删除的 .st
    removed_files: list[str] = []
    for existing in list(mirror_dir.rglob("*.st")):
        if ".git" in existing.parts:
            continue
        if existing.resolve() not in expected_files:
            rel = existing.relative_to(mirror_dir).with_suffix("").as_posix()
            existing.unlink()
            removed_files.append(rel)

    # 清理空文件夹
    for d in sorted(mirror_dir.rglob("*"), reverse=True):
        if d.is_dir() and ".git" not in d.parts:
            try:
                if not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                pass

    save_meta(mirror_dir, meta)

    commit_out = ""
    if commit_message:
        run_git(mirror_dir, ["add", "-A"])
        _, commit_out = run_git(mirror_dir, ["commit", "-m", commit_message])

    _, git_status = run_git(mirror_dir, ["status", "-s"])
    return {
        "ok": True,
        "mirror_dir": str(mirror_dir),
        "project_path": project_path,
        "total_objects": len(meta["objects"]),
        "updated_count": len(changed_files),
        "removed_count": len(removed_files),
        "updated_objects": changed_files,
        "removed_objects": removed_files,
        "git_status": git_status,
        "commit_output": commit_out,
    }


def _ensure_parent_folders(parent_path: str) -> None:
    if not parent_path:
        return
    segs = [s for s in parent_path.split("/") if s]
    cur = ""
    for seg in segs:
        next_p = f"{cur}/{seg}" if cur else seg
        chk = send_ipc("read_object", {"target": next_p}, timeout=10.0)
        if not chk.get("ok"):
            send_ipc("create_object", {"kind": "Folder", "name": seg, "parent": cur}, timeout=15.0)
        cur = next_p


def push_to_ide(
    mirror_override: str = "",
    target_filter: str = "",
    allow_delete: bool = False,
    auto_build: bool = False,
    auto_save: bool = False,
) -> dict:
    """
    将本地 src_mirror/*.st 中修改/新增（及可选删除）的对象推回当前打开的 CODESYS 工程。
    默认仅增量推送相对上次同步有变化的文件，毫秒级同步！
    """
    hb = read_heartbeat()
    if not hb or not hb.get("alive"):
        return {"ok": False, "error": "CODESYS MCP Watcher 未连接，无法推送。"}
    mirror_dir = resolve_mirror_dir(hb.get("project_path", ""), mirror_override)
    if not mirror_dir.exists():
        return {"ok": False, "error": f"镜像目录不存在：{mirror_dir}，请先执行 pull。"}

    meta = load_meta(mirror_dir)
    meta_objs = meta.get("objects", {})
    norm_filter = target_filter.replace("\\", "/").strip("/")
    if norm_filter.endswith(".st"):
        norm_filter = norm_filter[:-3]

    pushed_updated: list[dict] = []
    pushed_created: list[dict] = []
    pushed_deleted: list[str] = []
    errors: list[dict] = []

    disk_paths: set[str] = set()
    for st_file in sorted(mirror_dir.rglob("*.st")):
        if ".git" in st_file.parts:
            continue
        rel_path = st_file.relative_to(mirror_dir).with_suffix("").as_posix()
        disk_paths.add(rel_path)
        if norm_filter and rel_path != norm_filter and not rel_path.endswith("/" + norm_filter):
            continue

        content = st_file.read_text(encoding="utf-8-sig")
        cur_hash = sha256_text(content)
        old_meta = meta_objs.get(rel_path)

        # 未指定强制单文件且内容哈希未变 -> 跳过
        if (not norm_filter) and old_meta and old_meta.get("sha256") == cur_hash:
            continue

        if old_meta is not None:
            decl, impl = parse_st(content, old_meta)
            payload: dict = {"target": rel_path}
            if decl is not None and old_meta.get("has_declaration"):
                payload["declaration"] = decl
            if impl is not None and old_meta.get("has_implementation"):
                payload["implementation"] = impl
            res = send_ipc("write_object", payload, timeout=20.0)
            if res.get("ok"):
                old_meta["sha256"] = cur_hash
                pushed_updated.append({
                    "path": rel_path,
                    "lines_added": res.get("lines_added", 0),
                    "lines_removed": res.get("lines_removed", 0),
                })
            else:
                errors.append({"path": rel_path, "op": "write", "error": res.get("error", "")})
        else:
            # 工程中尚无该对象：检查是否已存在，不存在则自动创建
            chk = send_ipc("read_object", {"target": rel_path}, timeout=10.0)
            if chk.get("ok"):
                decl, impl = parse_st(content, chk)
                payload = {"target": rel_path}
                if decl is not None and chk.get("has_declaration"):
                    payload["declaration"] = decl
                if impl is not None and chk.get("has_implementation"):
                    payload["implementation"] = impl
                res = send_ipc("write_object", payload, timeout=20.0)
                if res.get("ok"):
                    meta_objs[rel_path] = {
                        "type": chk.get("type", ""),
                        "has_declaration": bool(chk.get("has_declaration")),
                        "has_implementation": bool(chk.get("has_implementation")),
                        "sha256": cur_hash,
                    }
                    pushed_updated.append({
                        "path": rel_path,
                        "lines_added": res.get("lines_added", 0),
                        "lines_removed": res.get("lines_removed", 0),
                    })
                else:
                    errors.append({"path": rel_path, "op": "write", "error": res.get("error", "")})
            else:
                spec = infer_create_spec(rel_path, content)
                if spec.get("parent") and spec.get("kind") != "Action":
                    _ensure_parent_folders(spec["parent"])
                res = send_ipc("create_object", spec, timeout=20.0)
                if res.get("ok"):
                    meta_objs[rel_path] = {
                        "type": res.get("type", spec["kind"]),
                        "has_declaration": spec.get("declaration") is not None,
                        "has_implementation": spec.get("implementation") is not None,
                        "sha256": cur_hash,
                    }
                    pushed_created.append({"path": rel_path, "kind": spec["kind"]})
                else:
                    errors.append({"path": rel_path, "op": "create", "error": res.get("error", "")})

    # 可选：同步删除本地已删掉的对象（默认关闭防误删）
    if allow_delete and not norm_filter:
        for old_p in sorted(list(meta_objs.keys()), reverse=True):
            if old_p not in disk_paths:
                res = send_ipc("delete_object", {"target": old_p}, timeout=15.0)
                if res.get("ok"):
                    meta_objs.pop(old_p, None)
                    pushed_deleted.append(old_p)
                else:
                    errors.append({"path": old_p, "op": "delete", "error": res.get("error", "")})

    meta["objects"] = meta_objs
    meta["synced_at"] = time.time()
    save_meta(mirror_dir, meta)

    result: dict = {
        "ok": len(errors) == 0,
        "mirror_dir": str(mirror_dir),
        "updated_count": len(pushed_updated),
        "created_count": len(pushed_created),
        "deleted_count": len(pushed_deleted),
        "updated": pushed_updated,
        "created": pushed_created,
        "deleted": pushed_deleted,
        "errors": errors,
    }

    if auto_build and len(errors) == 0:
        result["build"] = send_ipc("build", {"clean": False}, timeout=120.0)
    if auto_save and len(errors) == 0:
        result["save"] = send_ipc("save_project", {}, timeout=30.0)
    return result


def get_mirror_diff(mirror_override: str = "", pull_first: bool = False, target_filter: str = "") -> dict:
    if pull_first:
        pr = pull_from_ide(mirror_override=mirror_override)
        if not pr.get("ok"):
            return pr
    mirror_dir = resolve_mirror_dir("", mirror_override)
    if not mirror_dir.exists():
        return {"ok": False, "error": f"镜像目录不存在：{mirror_dir}"}
    ensure_git_repo(mirror_dir)

    _, status = run_git(mirror_dir, ["status", "-s"])
    diff_args = ["diff"]
    stat_args = ["diff", "--stat"]
    if target_filter:
        tf = target_filter.replace("\\", "/").strip("/")
        if not tf.endswith(".st"):
            tf += ".st"
        diff_args.extend(["--", tf])
        stat_args.extend(["--", tf])
    _, diff_stat = run_git(mirror_dir, stat_args)
    _, diff_text = run_git(mirror_dir, diff_args)
    return {
        "ok": True,
        "mirror_dir": str(mirror_dir),
        "git_status": status,
        "diff_stat": diff_stat,
        "diff": diff_text[:25000],
        "truncated": len(diff_text) > 25000,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="通用 CODESYS 双向 .st 源码镜像同步与 Git Diff 工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_pull = sub.add_parser("pull", help="从 CODESYS 拉取全部源码到本地 src_mirror")
    p_pull.add_argument("--mirror", default="", help="可选，手动指定镜像目录")
    p_pull.add_argument("--commit", default="", help="可选，拉取后自动提交一个 Git 快照")

    p_push = sub.add_parser("push", help="将本地 src_mirror 的修改增量推回 CODESYS")
    p_push.add_argument("--mirror", default="", help="可选，手动指定镜像目录")
    p_push.add_argument("--target", default="", help="可选，仅推送指定单个对象路径")
    p_push.add_argument("--allow-delete", action="store_true", help="允许同步删除本地已删掉的对象")
    p_push.add_argument("--build", action="store_true", help="推送完成后立即编译")
    p_push.add_argument("--save", action="store_true", help="推送完成后立即保存工程")

    p_diff = sub.add_parser("diff", help="查看当前 src_mirror 改动状态与逐行 Diff")
    p_diff.add_argument("--mirror", default="", help="可选，手动指定镜像目录")
    p_diff.add_argument("--pull-first", action="store_true", help="先从 CODESYS 拉取最新代码再对比")
    p_diff.add_argument("--target", default="", help="可选，过滤单个对象")

    args = parser.parse_args()
    if args.cmd == "pull":
        res = pull_from_ide(mirror_override=args.mirror, commit_message=args.commit)
    elif args.cmd == "push":
        res = push_to_ide(
            mirror_override=args.mirror,
            target_filter=args.target,
            allow_delete=args.allow_delete,
            auto_build=args.build,
            auto_save=args.save,
        )
    else:
        res = get_mirror_diff(
            mirror_override=args.mirror,
            pull_first=args.pull_first,
            target_filter=args.target,
        )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if not res.get("ok"):
        sys.exit(1)


if __name__ == "__main__":
    main()
