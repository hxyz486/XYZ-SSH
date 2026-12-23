# XYZ-SSH

**Rust 原生版 1.0.0 · Windows x64 · AGPL-3.0-only**

[下载安装包](https://github.com/hxyz486/XYZ-SSH/releases/download/v1.0.0/XYZ-SSH-Setup-1.0.0-x64.exe) · [下载便携版](https://github.com/hxyz486/XYZ-SSH/releases/download/v1.0.0/XYZ-SSH-Portable-1.0.0-x64.zip) · [发布说明与校验文件](https://github.com/hxyz486/XYZ-SSH/releases/tag/v1.0.0)

XYZ-SSH 把 SSH 终端、远程文件、服务器分析和数据库快照放在同一个桌面窗口。连接成功且 SFTP 就绪后，客户端按连接设置自动分析文件，保留每条结果的来源路径，并把报告存到本机。可以同时打开多台主机，也可以离线核对历史归档。

[使用说明](XYZ-SSH%20使用说明.md) · [项目许可证](LICENSE) · [第三方声明](THIRD_PARTY.txt)

![使用合成连接的启动页](docs/home.png)

## 安装与更新

使用 `XYZ-SSH-Setup-1.0.0-x64.exe`。如果本机安装了可验证的旧版 1.0.0，请先关闭程序。安装器会沿用原位置，在旁边的 `XYZ-SSH-旧版备份-*` 目录保存旧程序。新安装默认放在 `%LOCALAPPDATA%\Programs\XYZ-SSH`。

新版使用独立的连接配置和归档目录。旧版连接、主机指纹、登录信息、快捷指令和历史报告保留在原处，不自动导入。升级后第一次使用时请新建连接。

旧版与 Rust 版沿用相同的 1.0.0 版本号。打开「设置」，看到「Rust / GPUI」即可确认正在运行新版。也可以对照发布页的 SHA-256 核对安装包。

## 用法

1. 安装版运行 Setup，便携版解压后运行 `XYZ-SSH.exe`。首次启动新建 SSH 连接，或在「分析历史」中打开兼容的旧版归档。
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
| 只有 E01 或 QCOW2 镜像 | 本版没有镜像解析入口。开发测试用外部只读工具提供文件树，测试过程没有启动虚拟机 |

## 运行和数据边界

- 交互界面基于 GPUI。客户端业务、终端集成、分析、数据库读取以及安装与卸载程序均以 Rust 编写。无需另装 WebView、.NET 或 Python 运行时。第三方组件与系统接口包含原生依赖。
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
| `crates/transport` | SSH、SFTP、主机指纹及 Windows 伪终端 |
| `crates/analysis` | 只读文件分析、PVE、搜索、归档和静态预览 |
| `crates/database` | 本地业务快照、物理表、检索、统计和导出 |
| `crates/database/online` | 在线数据库的只读业务表快照 |
| `crates/setup` | 当前用户安装与卸载 |
| `crates/notices` | 校验与生成 Windows 第三方许可清单 |

在工程根目录执行。安装器内嵌客户端和卸载器，须按顺序构建。

```powershell
cargo build --release --locked
cargo build --manifest-path crates/setup/Cargo.toml --release --locked --bin XYZ-SSH-Uninstall
cargo run --manifest-path crates/notices/Cargo.toml --locked -- --check
cargo build --manifest-path crates/setup/Cargo.toml --release --locked --bin XYZ-SSH-Setup
```

主程序位于 `target\release\XYZ-SSH.exe`，安装器位于 `crates\setup\target\release\XYZ-SSH-Setup.exe`。若修改依赖，先用相同工具链构建两个项目，再去掉 `--check` 重新生成并核对 `THIRD_PARTY.txt`，最后重建安装器。

### 测试

```powershell
cargo fmt --check
cargo clippy --release --locked --all-targets -- -D warnings
cargo test --release --locked
foreach ($module in 'analysis','transport','database','database/online','setup','notices') {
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
