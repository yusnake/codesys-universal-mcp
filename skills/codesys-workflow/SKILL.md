---
name: codesys-workflow
description: >-
  当用户涉及任何 CODESYS V3.5 及 OEM IDE（原版 CODESYS、雷赛 LeadSys Studio、台达 DIADesigner-AX、汇川 InoProShop、施耐德等）的 PLC 工程开发、ST 代码修改、查看改动红绿 Diff、任务调度、硬件 IO 映射、库查询、交叉引用或原生编译时，使用本技能。
---

# CODESYS 通用工程与红绿 Diff 工作流

本技能配合同插件内的 `codesys-mcp`（30 个纯离线工具）工作，提供标准化的 CODESYS 离线工程开发、库与硬件管理及原生红绿 Diff 审查闭环。完整 30 工具参数清单与排坑速查见 [tools_reference.md](./references/tools_reference.md)。

---

## 一、连接检查与启动流程

1. 先调用 `codesys_status` 检查是否已有 CODESYS/OEM IDE 挂载了 `watcher.py`。
2. 若未连接：
   - 先调用 `codesys_list_ides` 查看本机已安装的所有 CODESYS / OEM IDE（自动支持原版、雷赛、台达、汇川、施耐德等）；
   - 如用户尚未打开 IDE，调用 `codesys_start_ide` 按品牌名启动对应 IDE 并挂载 Watcher；
   - **遇到 `WinError 740`（需管理员权限，如原版 CODESYS 3.5.21）**：引导用户双击本插件 `server\启动CODESYS_MCP模式.bat` 触发 UAC 提权，或手动打开 IDE 后点击菜单 **【工具 → 脚本 → 执行脚本】** 选中 `~/.gemini/config/plugins/codesys/server/watcher.py` 无损热挂载。
   - **严禁关闭或干扰用户已打开的无关 IDE 工程窗口**。

---

## 二、标准代码修改闭环（双向 `.st` 镜像 + 原生红绿 Diff）

解决直接改二进制 `.project` 看不到逐行对比的核心流程：

1. **建立/同步基线**：若工程同级尚无 `src_mirror/`，或用户在 IDE 中手动改过代码，先调用 `codesys_sync_pull` 一次性拉取全部文本对象到 `<工程目录>/src_mirror/*.st`（自动维护本地 Git 仓库）。
2. **本地编辑出原生红绿 Diff**：使用文件编辑工具直接修改 `src_mirror/<路径>.st`（文件格式为声明区 + `// ==================== IMPLEMENTATION ====================` + ST 实现区；纯声明对象如 GVL/DUT 无分隔符，纯实现对象如 Action 无分隔符）。
3. **审查 Diff**：必要时调用 `codesys_diff` 查看增删行数与逐行 Unified Diff 摘要。
4. **增量推回并原生编译**：调用 `codesys_sync_push(auto_build=True)` 将变动文件毫秒级推回 CODESYS 工程并触发 IDE 原生编译器。
   - 若出现编译 Error/Warning，结合 `codesys_search_code` 交叉引用精准定位修复，直至编译通过（目标 **0 错误 0 警告**）。
5. **保存工程**：确认编译通过后调用 `codesys_save_project`（高风险大重构前先传 `save_as_path` 另存备份）。

> 极小范围单点修改也可直接用 `codesys_replace_text`，它会自动返回标准 Unified Diff 并在后台同步更新 `src_mirror`。

---

## 三、诊断与配置直管要点

- **全工程交叉引用**：优先用 `codesys_search_code` 查某个变量在哪些 POU 被写入（`write`）或读取（`read_or_decl`），比逐个打开读取快得多。
- **硬件树与 IO 映射**：用 `codesys_get_devices_io` 查设备与通道名，用 `codesys_set_io_mapping` 精确绑定；需批量新增/更新/删除从站或伺服轴时，先用 `codesys_manage_devices(operation="search_repo")` 查精确 `device_type/id/version` 再 `add`/`update`/`remove`（顶层主控制器内置防误删保护）。
- **设备与伺服轴参数核对/批量修改**：用 `codesys_device_parameters` 按关键词（如 `Ratio`、`Velocity`、`Cycle`、`Virtual`）读取或批量写入参数，每次写入自动回读返回 `old -> new` 对照；改完硬件或轴参数后务必运行 `codesys_build` 验证一致性。
- **库仓库管理与引脚查阅**：先用 `codesys_search_library_repo` 查本机已安装库版本，再用 `codesys_manage_library` 执行 `add_library` / `add_placeholder` / `set_redirection` / `clear_redirection` / `remove`；写代码前不确定库接口时，先调 `codesys_inspect_library` 后台零干扰查阅（明文 `.library` 返回完整 ST 声明引脚，编译库返回完整符号树与元数据）。
- **任务调度管理**：用 `codesys_list_tasks` 查看各周期任务的 POU 调用顺序，用 `codesys_manage_task_calls` 执行 `add` / `remove` / `replace`。
- **PLCopenXML 导入注意**：`codesys_export_xml` 默认保留文件夹结构，因此用 `codesys_import_xml` 导回时，如希望还原原目录层级，`target_parent` 应留空（导入到 Application 根）。
- **老工程缺库弹窗**：`codesys_open_project` 会自动放行仅含单个【确定/OK】按钮的信息通知框并将原文写入返回值的 `dialogs` 字段，务必把其中的缺库提示转告用户；遇到【是/否】多选决策框时会保留给用户人工处理。

---

## 四、默认推荐的 PLC 工程组织规范

在新建工程或重构框架时（若目标项目无既定客户命名标准），优先遵循以下清晰可维护的风格：

- **分层清晰**：`01_DUT`（枚举/结构体）、`02_GVL`（常量/硬件映射/逻辑 IO/报警/系统状态/HMI/轴）、`03_FB`（纯底层通用功能块）、`04_PRG`（主控与工艺流程）。
- **`GVL_IO` 规范**：添加 `{attribute 'qualified_only'}`，使用 `xb_`（输入）/ `qb_`（输出）+ 清晰工艺语义命名，不混写硬端子号前缀，硬件映射统一在专用 IO 读写 Action 中集中转换。
- **工艺流程透明可手写**：`03_FB` 仅放纯底层通用功能块（单轴、气缸、滤波、时钟、龙门同步、从站禁用等），不在 `03_FB` 中黑盒封装工艺流程；主流程与并行辅助流程以清晰 Action 分治组织，便于现场调试手改。
- **图表规范**：画流程/状态机 Mermaid 图统一采用竖版 `flowchart TD`，不使用横向长图或 HTML 标签。
