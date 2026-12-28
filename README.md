# XYZ-SSH

**Rust 桌面版 v1.0.0 · Windows x64 · AGPL-3.0-only**

[下载 Windows 安装包](https://github.com/hxyz486/XYZ-SSH/releases/download/v1.0.0/XYZ-SSH-Setup-1.0.0-x64.exe) · [下载便携版](https://github.com/hxyz486/XYZ-SSH/releases/download/v1.0.0/XYZ-SSH-Portable-1.0.0-x64.zip) · [发布说明与校验文件](https://github.com/hxyz486/XYZ-SSH/releases/tag/v1.0.0)

[下载 AI 命令行版](https://github.com/hxyz486/XYZ-SSH/releases/download/cli-v1.0.0/XYZ-SSH-CLI-1.0.0-x64.zip) · [CLI 接入与命令说明](CLI.md) · [CLI 发布页](https://github.com/hxyz486/XYZ-SSH/releases/tag/cli-v1.0.0)

XYZ-SSH 在一个窗口中提供 SSH 终端、远程文件、服务器分析和数据库快照。连接服务器后，客户端可通过 SFTP 自动分析文件。也可以在首页直接选择 Linux E01 镜像，离线查看系统信息和登录记录。每条结果保留来源路径，便于核对原始文件。多台主机的结果可并排对照，并导出为 Markdown 或 JSON。

[使用说明](XYZ-SSH%20使用说明.md) · [项目许可证](LICENSE) · [第三方声明](THIRD_PARTY.txt)

![使用合成连接的启动页](docs/home.png)

## 给 AI 和脚本使用

独立的 Windows x64 命令行版直接读取本地 E01 和桌面版归档。它支持 UTF-8 JSON 请求、结构化摘要、按条件分页查询和 JSONL 输出。无需打开桌面程序。读取已有归档只需一个可执行文件。扫描镜像还需要本机 Python 和 Dissect。

```powershell
.\XYZ-SSH-CLI.exe schema
.\XYZ-SSH-CLI.exe doctor
.\XYZ-SSH-CLI.exe scan "D:\镜像\示例.E01" --save "D:\分析结果"
.\XYZ-SSH-CLI.exe query "D:\分析结果" --event failure --limit 5
```

[CLI 说明](CLI.md)包含标准输入示例、字段含义、分页和错误处理。只有显式指定 `scan --save` 才会新建归档。

## 安装与更新

关闭程序后，运行 `XYZ-SSH-Setup-1.0.0-x64.exe`。更新 Rust 桌面版时沿用已注册的安装位置、设置和归档。新安装默认放在 `%LOCALAPPDATA%\Programs\XYZ-SSH`。

本次更新沿用 v1.0.0 版本号。打开首页可以看到「只读分析 E01 镜像」。下载后可用[校验清单](https://github.com/hxyz486/XYZ-SSH/releases/download/v1.0.0/SHA256SUMS.txt)核对安装包。E01 读取需要另装 Python 和 Dissect，常规 SSH 功能无需这些组件。

从早期非 Rust 版本迁移时，原有配置和报告保留在原处，不自动导入。可在「分析历史」中选择兼容的旧归档。

## 用法

1. 安装版运行 Setup，便携版解压后运行 `XYZ-SSH.exe`。首页可新建 SSH 连接、只读分析 E01 镜像，或在「分析历史」中打开兼容的旧版归档。
2. 在「分析项目」搜索系统、应用栈、站点配置、容器、PVE 和登录记录等信息。单击记录展开来源路径。切换到「远程文件」或「终端」不会清空分析结果。
3. PVE 宿主机主要提供平台配置、虚拟机清单和任务时间线。若应用部署在来宾内，请分别连接获授权的来宾，或加载对应归档。在「多机对照」中并排查看和导出合并报告。
4. 数据库页支持本地或远程快照、分页、普通与正则搜索、隐藏空表、CSV 和 JSON 导出。勾选业务记录可将数据源、表名、行号和快照时间附入报告。

![使用合成业务记录的表格页](docs/table.png)

## 连接 PVE 能看到哪些数据

通过 SSH 连接宿主机，可以读取当前账号有权访问的 PVE 配置和任务日志。虚拟机磁盘文件中的网站、数据库与日志需要单独的来源。

| 手头的数据 | 查看方式 |
| --- | --- |
| 可连接的 PVE 宿主机 | 在「PVE」核对平台版本、虚拟机清单、网络配置和任务记录 |
| 可连接的来宾系统 | 分别建立 SSH 连接，通过「多机对照」比较各台服务器的结果 |
| XYZ-SSH 生成的归档 | 在「分析历史」中选择归档目录，离线查看已收录的记录 |
| 本地 Linux E01 | 在首页点「只读分析 E01 镜像」，或在「分析历史」点「分析 E01」，按系统分别归档 |
| PVE 镜像里的来宾 | 可读取 `/var/lib/vz/images/<VMID>/` 下无外部依赖的标准命名 QCOW2，暂不支持直接打开外部 QCOW2 |

## 离线镜像分析

每次选择 1 至 8 个本地 `.E01` 首段。同组文件需连续编号并放在同一目录。程序读取分区表、LVM2、ext2/3/4 和 XFS，按系统检查版本文件、SSH 认证日志、部分轮转及 gzip 日志、`wtmp` 和 PVE 任务。每份镜像最多 8 个系统，最多提取 64 MiB，每个系统最多 16 MiB。详见[使用说明](XYZ-SSH%20使用说明.md)。

「基础信息」给出主要发行版和补充版本、认证日志成功和失败条数、成功账号去重数及跨文件相同行数。「登录记录」保留来源行号。`wtmp` 单独统计。请结合「镜像读取范围」和「采集记录」复核未能读取的部分。段号、尾段、数据块总数和归档校验无法替代原镜像的完整性鉴定。

```powershell
.\XYZ-SSH.exe --e01 "D:\镜像\服务器一.E01" "D:\镜像\服务器二.E01"
```

## 运行和数据边界

- 交互界面基于 GPUI。客户端、终端、分析引擎、数据库读取以及安装与卸载程序以 Rust 编写。E01 入口已在 Python 3.11 上验证。嵌入的 `assets/ewf_reader.py` 以隔离模式调用 `dissect.evidence`、`dissect.volume`、`dissect.extfs`、`dissect.xfs` 和 `dissect.hypervisor`。这些运行组件不随安装包分发。
- 原生版使用独立的 `%LOCALAPPDATA%\XYZ-SSH-Rust` 目录存放设置、连接和主机指纹。在同一 Windows 用户下，安装版和便携版共用这份配置。可选密码保存使用 DPAPI 并绑定服务器指纹。
- 自动分析通过 SFTP 读取，不自动执行远端指令。终端和文件管理包含写入操作，请只在授权副本上使用。分析归档、表格和摘录可能包含业务数据，应妥善保管。
- 归档位于可执行文件同级的 `分析数据-Rust`。打开时核对 `analysis.json`、`report.md`、`collection.json` 与 `index.json` 的 SHA-256 记录。校验可发现文件与索引不一致，不能替代来源鉴定或数字签名。
- 仅读取受支持的数据格式。SQLite、SQL、CSV、TSV、JSON 及部分 MySQL、PostgreSQL 物理文件可作快照分析。在线数据库限定为明确指定的 MySQL 或 PostgreSQL 业务表。预览和导出不包含登录凭据等受限字段。
- 深入分析对具备配套表结构的 InnoDB 业务记录进行审核和提现汇总。自动核对最多检查 128 份表结构并尝试 8 张表，设有 96 MiB 数据和 100 秒时间预算。请核对字段注释、页面含义、金额单位和分析范围。物理快照不重放事务日志。
- 在「数据库」查看已加载快照的业务账号与数据库角色统计。「网站」汇总可能的口令散列接口，「算法」展示已识别的数据库默认认证策略。统计和静态线索无法证明某个账号的认证方式。软件不恢复网站或数据库密码。
- 本版不直接挂载磁盘镜像或启动虚拟机，HTML 仅支持过滤后的本机静态预览。旧版专项业务规则尚未全部迁移。

### 通过命令行打开归档

```powershell
.\XYZ-SSH.exe --archives "D:\案件副本\分析数据"
```

参数也可以指向包含 `index.json` 的单次归档目录。批量模式最多加载 8 个来源的最新记录。

## 工程与构建

在 Windows x64 上用 Rust MSVC 工具链、Visual Studio C++ 构建工具和 Windows SDK 构建。本次使用 Rust 1.100.1、GPUI 0.3.0、gpui-component 1.1.0。每个独立 crate 保留各自的锁文件。默认输出路径依赖 Cargo 的默认 target 目录。

| 目录 | 职责 |
| --- | --- |
| `src` | GPUI、会话状态、界面、文件和表格交互、业务核对与配置 |
| `assets/ewf_reader.py` | E01 只读镜像适配器，供桌面版和 CLI 共用 |
| `crates/cli` | 面向 AI 的独立离线命令行程序和进程级测试 |
| `crates/transport` | SSH、SFTP、主机指纹及 Windows 伪终端 |
| `crates/analysis` | 只读文件分析、PVE、搜索、归档和静态预览 |
| `crates/database` | 本地业务快照、物理表、检索、统计和导出 |
| `crates/database/online` | 在线数据库的只读业务表快照 |
| `crates/setup` | 当前用户安装与卸载 |
| `crates/notices` | 校验与生成 Windows 第三方许可清单 |

在工程根目录执行。仅需 CLI 时，单独构建 `crates/cli` 即可。安装器内嵌桌面客户端和卸载器，须按顺序构建。

```powershell
cargo build --manifest-path crates/cli/Cargo.toml --release --locked
cargo build --release --locked
cargo build --manifest-path crates/setup/Cargo.toml --release --locked --bin XYZ-SSH-Uninstall
cargo run --manifest-path crates/notices/Cargo.toml --locked -- --check
cargo build --manifest-path crates/setup/Cargo.toml --release --locked --bin XYZ-SSH-Setup
```

主程序位于 `target\release\XYZ-SSH.exe`，安装器位于 `crates\setup\target\release\XYZ-SSH-Setup.exe`。若修改依赖，先用相同工具链构建桌面版、CLI 和安装程序相关项目，再去掉 `--check` 重新生成并核对 `THIRD_PARTY.txt`，最后重建安装器。

### 测试

```powershell
cargo fmt --check
cargo clippy --release --locked --all-targets -- -D warnings
cargo test --release --locked
python -B -X utf8 -m unittest discover -s tests -p test_ewf_reader.py
foreach ($module in 'analysis','cli','transport','database','database/online','setup','notices') {
    cargo test --manifest-path "crates/$module/Cargo.toml" --locked
    if ($LASTEXITCODE) { throw "测试未通过 $module" }
}
```

安装器的静态检查需要先构建同一配置下的卸载器。完成上方构建后，可执行 `cargo clippy --manifest-path crates/setup/Cargo.toml --release --locked --all-targets -- -D warnings`。

可选的 `ui-smoke` 特性用于隔离界面回归，程序会自动截图并退出。请用单独的构建目录运行此项测试。

```powershell
cargo run --locked --release --target-dir build/gui-test --features ui-smoke
```

正式交付仅使用未启用 `ui-smoke` 的普通 release 构建。测试截图中的主机和表格数据均为合成示例。
