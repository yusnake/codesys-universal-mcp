# CODESYS Universal MCP 工具速查与排坑参考

## 一、30 个纯离线工具一览

### 1. IDE 发现与工程生命周期（6 个）
| 工具名 | 关键参数 | 说明 |
| :--- | :--- | :--- |
| `codesys_list_ides` | 无 | 扫描本机全部 CODESYS / OEM IDE（原版、雷赛、台达、汇川、施耐德等） |
| `codesys_status` | 无 | 检查当前 Watcher 心跳、PID、宿主 IDE、Python 版本、打开的工程与 `src_mirror` 状态 |
| `codesys_start_ide` | `ide_query`, `exe_path`, `profile`, `project_path`, `wait_seconds` | 启动指定 IDE 并自动挂载无感常驻 Watcher |
| `codesys_open_project` | `path` | 静默打开 `.project`，自动上报并跳过非破坏性单按钮信息弹窗 |
| `codesys_save_project` | `save_as_path`（可选） | 保存或另存备份当前工程 |
| `codesys_close_project` | 无 | 关闭当前工程（保持 IDE 窗口常驻） |

### 2. 代码树与对象增删改查（7 个）
| 工具名 | 关键参数 | 说明 |
| :--- | :--- | :--- |
| `codesys_get_tree` | `root_path`（空=Application，`/` 或 `Device` 查全树） | 获取对象树及文本声明/实现标志 |
| `codesys_read_object` | `target` | 读取 POU/Action/Method/Property/GVL/DUT/PersistentVars 源码 |
| `codesys_write_object` | `target`, `declaration`, `implementation` | 原地修改对象（保留 GUID 与绑定），返回 Unified Diff 并同步镜像 |
| `codesys_replace_text` | `target`, `old_text`, `new_text`, `section`, `replace_all` | 局部精确替换，返回替换数与 Unified Diff 并同步镜像 |
| `codesys_create_object` | `parent`, `name`, `kind`, `pou_type`, `dut_type`, `return_type`, `declaration`, `implementation` | 新建 Folder/GVL/DUT/POU/Action/Method/Property |
| `codesys_delete_object` | `target` | 删除对象并同步清理本地镜像 |
| `codesys_rename_object` | `target`, `new_name`, `new_parent` | 重命名或移动对象并同步镜像 |

### 3. 双向 `.st` 镜像与红绿 Diff（3 个）
| 工具名 | 关键参数 | 说明 |
| :--- | :--- | :--- |
| `codesys_sync_pull` | `mirror_dir`, `commit_message` | 高速全量拉取文本对象到 `src_mirror/*.st`，维护本地 Git |
| `codesys_sync_push` | `mirror_dir`, `target`, `allow_delete`, `auto_build`, `auto_save` | 按 SHA-256 增量推回本地改动与新增文件，可选自动编译与保存 |
| `codesys_diff` | `mirror_dir`, `pull_first`, `target` | 查看 `src_mirror` Git 变更状态与逐行 Unified Diff |

### 4. 任务调度、硬件树/轴参数与库管理（10 个）
| 工具名 | 关键参数 | 说明 |
| :--- | :--- | :--- |
| `codesys_list_tasks` | 无 | 读取全部任务的类型、优先级、周期及 POU 调用顺序 |
| `codesys_manage_task_calls` | `task_name`, `operation` (`add`/`remove`/`replace`), `pou_name`, `new_pou_name`, `index` | 直接增删改任务调用列表 |
| `codesys_get_devices_io` | `device_name`, `include_empty` | 读取硬件设备树、SoftMotion 伺服轴及 IO 映射 |
| `codesys_set_io_mapping` | `device_name`, `channel`, `variable` | 绑定或清空硬件通道的变量映射 |
| `codesys_manage_devices` | `operation` (`search_repo`/`add`/`update`/`remove`), `query`, `vendor`, `parent_device`, `name`, `target_device`, `device_type`, `device_id`, `device_version`, `index` | 搜索本机设备库，按 DeviceID 增删更新 EtherCAT/本地总线从站与伺服轴（内置主控防误删保护） |
| `codesys_device_parameters` | `device_name`, `operation` (`read`/`write`), `query`, `max_results`, `updates` | 过滤读取或批量修改设备/伺服轴参数（电子齿轮比、限位、周期、虚实轴等），写入自动回读对照 |
| `codesys_list_libraries` | 无 | 跨中英文界面查询库管理器全部已引用库与占位符解析版本 |
| `codesys_search_library_repo` | `query`, `company`, `max_results` | 搜索本机已安装库仓库（版本、厂商、命名空间、文件路径） |
| `codesys_manage_library` | `operation` (`add_library`/`add_placeholder`/`set_redirection`/`clear_redirection`/`remove`), `library_title`, `version`, `company`, `placeholder_name` | 工程库管理器添加库、添加/重定向/清除占位符版本或移除库 |
| `codesys_inspect_library` | `library_title`, `version`, `company`, `symbol_filter`, `export_path`, `max_symbols` | 后台零干扰打开指定库，提取元信息、依赖、完整符号树与明文声明引脚（可选导出 `.md`/`.json`） |

### 5. 全文搜索、XML 与原生编译（4 个）
| 工具名 | 关键参数 | 说明 |
| :--- | :--- | :--- |
| `codesys_search_code` | `query`, `regex`, `case_sensitive`, `max_results` | 全工程代码搜索与变量交叉引用（精准行号 + 读写区分） |
| `codesys_export_xml` | `xml_path`, `target`, `recursive` | 导出标准 PLCopenXML（默认保留文件夹结构） |
| `codesys_import_xml` | `xml_path`, `target_parent` | 导入 PLCopenXML（导回带目录结构的文件时 `target_parent` 留空） |
| `codesys_build` | `clean` | 调用 IDE 原生编译器，返回结构化 Error/Warning 列表 |

---

## 二、典型问题与排坑

1. **`WinError 740`（请求的操作需要提升）**：原版 CODESYS 等 64 位版本若设为管理员运行，子进程无法直接拉起。请让用户双击插件目录 `server\启动CODESYS_MCP模式.bat` 触发 UAC，或手动打开 IDE 后从【工具 → 脚本 → 执行脚本】挂载 `server\watcher.py`。
2. **多实例隔离**：默认 IPC 路径为 `%LOCALAPPDATA%\CodesysMCP`，需要同时连两套不同品牌 IDE 时，为对应会话指定不同环境变量 `CODESYS_MCP_IPC_DIR`。
3. **无锁界面与热切换**：`watcher.py` 使用 `WinForms.Timer` 无感常驻，不会锁死 IDE 菜单与 `Alt+F8` 下载；重复执行会自动替换旧定时器，零副作用。
