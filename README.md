<p align="center">
  <img src="assets/logo.svg" width="96" height="96" alt="CODESYS Universal MCP Logo" />
</p>

<h1 align="center">CODESYS Universal MCP &amp; Antigravity Plugin</h1>

<p align="center">
  <b>零第三方依赖、纯离线、全品牌通用的 CODESYS V3.5 / OEM 本地 MCP Server + 双向 <code>.st</code> 源码镜像红绿 Diff 工作流插件</b>
</p>

<p align="center">
  <img alt="Python 3" src="https://img.shields.io/badge/MCP%20Server-Python%203%20Stdlib%20Only-3776AB?logo=python&logoColor=white">
  <img alt="ScriptEngine" src="https://img.shields.io/badge/Watcher-IronPython%202.7%20%26%20Python%203-34D399">
  <img alt="Tools" src="https://img.shields.io/badge/Offline%20Tools-30-0F4C81">
  <img alt="License" src="https://img.shields.io/badge/License-MIT-green">
</p>

---

## 为什么做这个项目？

用 AI 辅助开发 CODESYS PLC 工程时，通常会遇到四个痛点：
1. **二进制 `.project` 看不见 Diff**：直接改工程内部对象，编辑器无法呈现逐行红绿对比，代码审查困难；
2. **脚本锁死 IDE 界面**：传统 `--runscript` 阻塞模式会让菜单变灰，工程师无法随时手动编辑或按 `Alt+F8` 下载；
3. **品牌与版本碎片化**：原版 CODESYS（SP11~SP22+，IronPython 2.7 / Python 3）、雷赛 LeadSys Studio、台达 DIADesigner-AX、汇川 InoProShop、施耐德 Machine Expert 等目录、Profile、中英文节点名与 API 细节各不相同；
4. **真机安全顾虑**：工业设备现场绝不能允许 AI 绕过工程师擅自在线登录、强置 IO 或下载程序。

本插件用 **纯 Python 标准库（零第三方包）** 一次性解决上述全部问题：
- **双向 `.st` 镜像 + 原生红绿 Diff**：在本地 `src_mirror/*.st` 编辑出原生 Git 红绿对比，按 SHA-256 增量推回 CODESYS 工程并自动调用原生编译器验证；
- **`WinForms.Timer` 无感常驻**：挂载脚本 0.01 秒返回，IDE 界面完全不锁定，并在底部消息窗口实时播报每次改动行数；
- **全品牌跨中英文自动探测**：自动扫描本机全部 CODESYS / OEM 安装目录，所有系统对象按标准 **CODESYS TypeGuid** 识别，同时兼容 IronPython 2.7 与 Python 3；
- **严格纯离线安全红线**：30 个工具全部聚焦离线工程读写、库与硬件树配置、诊断与编译，**零在线登录 / 下载 / 变量强置 / 启停 PLC 接口**。

---

## 兼容软件矩阵

| 类别 | 支持软件 | 兼容机制 |
| :--- | :--- | :--- |
| **原版 CODESYS** | CODESYS V3.5 SP11 ~ SP22+（32/64 位） | 自动识别安装路径与 Profile，自动处理 WinError 740 UAC 提权 |
| **国产主流 OEM** | 雷赛 LeadSys Studio、台达 DIADesigner-AX / DIAStudio、汇川 InoProShop、禾川 HCPWorks3 / HCFA、固高、信捷等 | 支持 4 层嵌套目录自动探测，也支持 `CODESYS_EXE` / `CODESYS_PROFILE` 环境变量 |
| **欧美主流 OEM** | 施耐德 Machine Expert / SoMachine、WAGO e!COCKPIT、博世 ctrlX PLC Engineering、ABB Automation Builder 等 | 系统节点统一按 CODESYS TypeGuid 识别，完全不依赖中英文界面语言 |

---

## 核心工作流

```mermaid
flowchart TD
    A["1. 拉取工程基线\ncodesys_sync_pull"] --> B["2. 在 src_mirror/*.st 中编辑\n(编辑器原生红绿 Diff)"]
    B --> C["3. 审查逐行改动\ncodesys_diff / Git 面板"]
    C --> D["4. 增量推回 + 原生编译\ncodesys_sync_push(auto_build=true)"]
    D --> E{"编译 0 错误?"}
    E -- 否 --> B
    E -- 是 --> F["5. 保存 .project\ncodesys_save_project"]
    F --> G["6. 工程师在 IDE 手动 Alt+F8 下载调试"]
```

---

## 快速安装

### 方式一：作为 Antigravity Plugin 安装（推荐，支持一键启停）

直接克隆到 Antigravity 全局插件目录即可零配置生效：

```bash
git clone https://github.com/yusnake/codesys-universal-mcp.git "%USERPROFILE%\.gemini\config\plugins\codesys"
```

或者先克隆到任意目录后，双击运行仓库根目录的 **`install.bat`** 自动安装/更新到 `%USERPROFILE%\.gemini\config\plugins\codesys`。

> 安装完成后，在 Antigravity **Customizations（自定义）** 页面即可看到 **CODESYS Universal** 插件：做 PLC 时开启，做非 PLC 项目时关闭即可彻底释放上下文。

### 方式二：作为通用本地 MCP Server 接入（Claude Desktop / Cursor / Windsurf 等）

在你的客户端 MCP 配置文件中加入：

```json
{
  "mcpServers": {
    "codesys-mcp": {
      "command": "python",
      "args": ["<你的克隆路径>/codesys-universal-mcp/server/codesys_mcp_server.py"],
      "env": {
        "PYTHONIOENCODING": "utf-8"
      }
    }
  }
}
```

---

## 如何在 CODESYS / OEM IDE 中接通？

- **热挂载到已打开的 IDE（最推荐，无损接管）**：
  在 IDE 菜单点击 **【工具 → 脚本 → 执行脚本】**（`Tools -> Scripting -> Execute Script File...`），选中 `server\watcher.py`；底部消息窗口出现 `[CODESYS MCP] 通用无感常驻 Watcher 已挂载成功` 即可开始使用。
- **双击快捷启动器**：
  双击 `server\启动CODESYS_MCP模式.bat` 自动列出并选择本机任意 CODESYS/OEM IDE 启动（自动处理需要管理员权限的 WinError 740 UAC 弹窗），也支持直接把 `.project` 文件拖到 `.bat` 上打开。
- **直接由 AI 唤起**：
  在对话中让 AI 调用 `codesys_list_ides` 与 `codesys_start_ide` 按品牌名拉起 IDE。

---

## 30 个纯离线 MCP 工具一览

<details open>
<summary><b>1. IDE 发现与工程生命周期（6 个）</b></summary>

- `codesys_list_ides`：扫描本机所有已安装的 CODESYS / OEM IDE 及可用 Profile
- `codesys_status`：查看当前 Watcher 心跳、宿主 IDE、PID、Python 版本、打开的工程与镜像状态
- `codesys_start_ide`：按品牌/路径启动可见 IDE 并自动挂载 Watcher
- `codesys_open_project`：静默打开 `.project`（自动收集并放行仅含单个【确定】按钮的缺库等提示框，多选决策框绝不代点）
- `codesys_save_project`：保存或另存为备份当前工程
- `codesys_close_project`：关闭当前工程（IDE 窗口保持常驻）

</details>

<details open>
<summary><b>2. 代码树与对象读写（7 个）</b></summary>

- `codesys_get_tree`：获取 Application 代码树或完整 Device 硬件树
- `codesys_read_object`：读取 POU / Action / Method / Property / GVL / DUT / PersistentVars 源码
- `codesys_write_object`：原地写入声明/实现（保持原 GUID 与绑定不变），返回 Unified Diff 并同步镜像
- `codesys_replace_text`：局部精确字符串替换，返回替换数与 Unified Diff 并同步镜像
- `codesys_create_object`：新建 Folder / GVL / DUT / POU / Action / Method / Property
- `codesys_delete_object`：删除对象并同步清理镜像文件
- `codesys_rename_object`：重命名或移动对象并同步更新镜像

</details>

<details open>
<summary><b>3. 双向 .st 镜像与红绿 Diff（3 个）</b></summary>

- `codesys_sync_pull`：一次性批量高速拉取全部文本对象到 `src_mirror/*.st` 并维护本地 Git
- `codesys_sync_push`：按 SHA-256 增量推回本地改动与新增文件，支持 `auto_build` 与 `auto_save`
- `codesys_diff`：输出 `src_mirror` Git 改动状态与逐行 Unified Diff（支持 `pull_first=true` 捕获 IDE 手改）

</details>

<details open>
<summary><b>4. 任务调度、硬件树 / 伺服轴参数与库管理（10 个）</b></summary>

- `codesys_list_tasks`：读取全部任务名称、类型、周期、优先级及 POU 调用列表
- `codesys_manage_task_calls`：对指定任务执行 `add` / `remove` / `replace`（跨全版本兼容）
- `codesys_get_devices_io`：读取完整硬件设备树（控制器、EtherCAT 主从站、SoftMotion 轴、IO 模块）与通道映射
- `codesys_set_io_mapping`：直接绑定或清除指定硬件通道的工程变量映射
- `codesys_manage_devices`：搜索本机设备库（`search_repo`），按 DeviceID 往控制器/EtherCAT 总线下添加从站或伺服轴（`add`）、更新设备版本（`update`）或移除从站（`remove`，内置顶层主控防误删保护）
- `codesys_device_parameters`：按名称/关键词读取或批量修改设备与伺服轴参数（如电子齿轮比、限位、总线周期、虚实轴等），写入自动回读返回 `old -> new` 对照
- `codesys_list_libraries`：跨中英文界面查询库管理器全部已引用库与占位符解析版本
- `codesys_search_library_repo`：搜索本机全部已安装库仓库（版本、厂商、命名空间与磁盘路径）
- `codesys_manage_library`：对工程库管理器执行 `add_library` / `add_placeholder` / `set_redirection` / `clear_redirection` / `remove`
- `codesys_inspect_library`：零干扰后台打开指定库，提取元信息、依赖、完整符号目录树及明文库 FB/DUT 引脚声明（可选导出 `.md`/`.json`）

</details>

<details open>
<summary><b>5. 全文搜索、XML 与原生编译（4 个）</b></summary>

- `codesys_search_code`：全工程文本/正则检索与变量交叉引用（精准行号 + 读/写性质判定）
- `codesys_export_xml` / `codesys_import_xml`：标准 PLCopenXML 导出与导入
- `codesys_build`：调用 IDE 原生编译器（增量或清理全量重编），返回结构化 Error / Warning 列表

</details>

---

## 目录结构

```text
codesys-universal-mcp/
├── plugin.json                         # Antigravity 插件清单
├── mcp_config.json                     # 跨机器相对路径 MCP 配置
├── install.bat                         # Windows 一键安装为 Antigravity 全局插件
├── assets/
│   └── logo.svg                        # 128x128 透明底矢量图标
├── rules/
│   └── AGENTS.md                       # 插件生效期间的离线安全与红绿 Diff 规则
├── skills/
│   └── codesys-workflow/
│       ├── SKILL.md                    # 标准双向红绿 Diff 工程工作流 Skill
│       └── references/
│           └── tools_reference.md      # 25 工具详细参数与排坑手册
└── server/
    ├── codesys_mcp_server.py           # 零依赖 Python 3 Stdio MCP Server
    ├── watcher.py                      # 跨 IronPython 2.7 & Python 3 无锁常驻桥接脚本
    ├── codesys_sync.py                 # 双向 .st 镜像与 Git Diff 引擎
    ├── ide_discovery.py                # 全品牌 CODESYS / OEM 自动发现模块
    ├── launcher.py                     # 多 IDE 交互式启动器（自动 UAC 提权）
    ├── 启动CODESYS_MCP模式.bat
    ├── 同步镜像并查看Diff.bat
    └── 一键推回CODESYS并编译.bat
```

---

## 安全声明

本工具严格遵循 **离线开发辅助边界**：
- 不包含任何在线登录、下载代码到 PLC、变量强置、设备启停或固件操作接口；
- 仅操作离线 `.project` 工程文件、本地 `src_mirror/*.st` 源码镜像及 IDE 本地编译器；
- 真机联调、安全互锁确认与 `Alt+F8` 下载均完全由现场工程师人工把控。

## License

[MIT](./LICENSE)
