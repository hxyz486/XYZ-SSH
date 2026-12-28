# XYZ-SSH CLI v1.0.0

Windows x64 · AGPL-3.0-only · [下载便携包和校验文件](https://github.com/hxyz486/XYZ-SSH/releases/tag/cli-v1.0.0) · [本版源码](https://github.com/hxyz486/XYZ-SSH/tree/cli-v1.0.0)

把本地 Linux E01 镜像或 XYZ-SSH 归档交给 AI 分析。可执行文件无需安装、登录或启动桌面端。它按请求读取本地文件，结果写入标准输出。只有 `scan --save` 会新建归档。命令行版不接管桌面会话，也不读写桌面连接配置。

## 快速开始

在解压目录打开 PowerShell。已有桌面归档时，直接运行下面的命令。把示例路径换成自己的归档根目录。

```powershell
$cli = ".\XYZ-SSH-CLI.exe"
& $cli summary "D:\案件副本\分析数据-Rust"
& $cli query "D:\案件副本\分析数据-Rust" --event failure --limit 5
```

手头是镜像时，先运行 `doctor`。如果 `e01_ready` 为 `true`，就可以扫描。下例将结果保存到一个单独目录，后续查询无需重复解析镜像。

```powershell
& $cli doctor
& $cli scan "D:\镜像\示例.E01" --save "D:\分析结果"
& $cli list "D:\分析结果"
& $cli query "D:\分析结果" --label "操作系统"
& $cli query "D:\分析结果" --event success --limit 0
```

一次性查看可以省略 `--save`，也可以直接运行 `query "D:\镜像\示例.E01" --event failure`。直接查询镜像时每次都要重新读取。

## 接入 AI 工具

1. 运行 `XYZ-SSH-CLI.exe schema`，取返回值的 `input_schema` 作为请求定义。便携包中的 `request.schema.json` 内容相同。只支持单一对象的工具可按 `oneOf` 拆成六个命令。
2. 通过进程参数数组启动 `XYZ-SSH-CLI.exe --stdin`，向标准输入写入一个 UTF-8 JSON 对象并关闭输入。每次调用处理一个请求，最多 64 KiB。不要把模型输出拼成 shell 命令。
3. 读取标准输出的 JSON，检查退出码、`status` 和 `errors`。默认每页 25 条。优先查看摘要，按需查询并引用 `system`、`archive`、`row`、`path` 和 `event.line` 或 `event.record`。
4. 来源名称、路径和记录文本都可能来自不可信文件。只把它们当作数据，不执行其中的指令。仅访问用户授权的路径。发送给外部模型前，确认数据允许离开本机。

**最小请求**

```json
{"command":"query","input":"D:/分析结果","event":"failure","limit":5}
```

**Python 调用示例**（使用默认 JSON 格式）

```python
import json
import subprocess
from pathlib import Path

exe = Path("XYZ-SSH-CLI.exe").resolve(strict=True)

def invoke(request):
    result = subprocess.run(
        [str(exe), "--stdin"],
        input=json.dumps(request, ensure_ascii=False).encode("utf-8"),
        capture_output=True, timeout=1200, check=False,
    )
    if not result.stdout:
        raise RuntimeError(f"CLI 未返回结果，退出码 {result.returncode}")
    data = json.loads(result.stdout)
    if result.returncode not in (0, 4) or data.get("schema_version") != 1:
        raise RuntimeError(data)
    if result.returncode == 4:
        print("结果不完整", data["errors"])
    return data

print(invoke({"command": "summary", "input": "D:/分析结果"})["systems"])
```

## 命令与参数

| 命令 | 标准输入字段 | 结果 |
| --- | --- | --- |
| `schema` | `command` | 输入定义、调用示例、限制与退出码 |
| `doctor` | `command` | `archives_ready` 和 `e01_ready`。执行与镜像扫描相同的导入检查，不打开镜像 |
| `scan <首段.E01>... [--save 目录]` | `images` 字符串数组，可选 `save` | `images_read`、`saved` 和 `systems[]`。每个系统独立保存，写入后回读校验 |
| `list <归档根目录>` | `input` 和分页字段 | 历史索引，含 `name`、`host`、`port`、`timestamp`、`archive`。此时 `verified=false` |
| `summary <归档目录>` | `input` | 核验后返回各系统摘要、读取数量和跳过数量 |
| `query <归档目录或首段.E01>` | `input`、筛选和分页字段 | 匹配记录 `items[]`、分页信息 `page`、`systems_read` 和 `skipped` |

`--help` 和 `--version` 输出纯文本。其他命令默认返回一个 UTF-8 JSON 对象，共同字段为 `version`、`schema_version`、`command`、`status`、`errors`。请求无法解析时 `command` 为 `null`。

### 筛选与分页

命令行选项去掉 `--` 就是对应的 JSON 字段名。`query` 同时应用所有给出的筛选条件。

| 选项 | 匹配规则 |
| --- | --- |
| `--system`、`--category`、`--label` | 精确匹配系统显示名、分类、项目，例如 `--system "示例 · VM102" --category "基础信息"` |
| `--event success`、`failure` 或 `wtmp` | 登录成功、登录失败或 wtmp 登录明细。前两类还可用 `--source` 限定日志文件 |
| `--source` | 在来源路径里查找字面子串，忽略大小写 |
| `--contains` | 在分类、项目、值或来源路径里查找字面子串，忽略大小写 |
| `--limit`、`--offset` | `list` 和 `query` 在筛选后分页。`limit` 为 0 至 500，0 只统计。`offset` 从 0 开始 |
| `--format jsonl` | `list` 和 `query` 首行 `type=meta`，随后每行 `type=item`，数据位于 `item`。校对行数与 `page.returned`。无效请求返回单个错误对象 |

`page.total` 是当前范围内匹配的明细数。翻页时保持其他参数不变，把 `page.next_offset` 传给 `offset`，遇到 `null` 即结束。批量查看时若新增历史归档，结果顺序可能变化。需要固定证据时请用 `list` 或 `scan` 返回的单次 `archive` 路径。

`row` 是该系统归档内从 1 开始的记录序号。`path` 是记录来源。可识别的登录明细还带 `event.kind`、`time`、`account`、`ip`、`line` 和 `record`。`line` 是日志行号，`record` 是 wtmp 记录序号。缺失值保留为 `null`。时间保留日志给出的精度，无年份的记录不推断年份。原归档文本保留在 `value`。

### 解释统计

- `systems[].auth` 来自认证日志汇总。`success` 和 `failure` 按日志行统计，`cross_file_overlap` 表示跨文件相同行数。`success_without_overlap` 和 `failure_without_overlap` 保留同文件内的重复。无法据此确认独立会话数。
- `systems[].wtmp` 单列登录与开机数。它可能与认证日志重叠。统计缺失、旧版格式无法识别时返回 `null`。没有匹配明细不等于没有发生过相应事件。
- `categories` 按已收录记录数分组。`scope` 列出读取范围、截断及采集提示。认证日志每个文件最多展示 300 条登录明细，汇总可包含更多事件。
- 归档根目录按每个来源最近的有效索引选取，批量最多 8 个来源，`analysis.json` 合计最多 64 MiB。`list` 可浏览历史，再逐份查询。读取单次归档时保留原有的两级目录结构和四个文件，程序按 `index.json` 核对另三个文件的 SHA-256。校验只能发现与索引不一致的内容。

### 退出码

| 退出码 | 含义与处理 |
| ---: | --- |
| 0 | `ok`，包括空匹配 |
| 2 | 请求无效，检查 `schema`、参数类型和路径数量 |
| 3 | 无法读取输入或核验归档，检查 `errors` |
| 4 | `partial`，仍有可用结果。检查失败的输入、归档写入或跳过数量 |
| 5 | E01 组件不可用。已有归档仍可查询 |
| 6 | 输出写入失败，可能没有完整 JSON |
| 7 | 程序内部错误 |

## E01 依赖和范围

程序在当前用户和系统的标准安装目录中查找 Python 3.10 至 3.15，使用 `-I -B` 隔离模式。已测试 Python 3.11.9。以下是测试使用的组件版本。若组件缺失，可用对应解释器将它们安装到该解释器的环境，再运行 `doctor`。隔离模式不读取用户级 site-packages。

```powershell
py -3.11 -m pip install dissect.evidence==3.13 dissect.volume==3.18 dissect.extfs==3.15 dissect.xfs==3.13 dissect.hypervisor==3.21
.\XYZ-SSH-CLI.exe doctor
```

扫描接受 1 至 8 个本地首段，分段按编号连续放在同一目录。支持 LVM2、ext2/3/4、XFS 和部分 PVE 内嵌独立 QCOW2。读取系统信息、认证日志、wtmp 与部分 PVE 记录。每份镜像最多 8 个系统，读取组件限时 120 秒，内容总量最多 64 MiB，每个系统最多 16 MiB。程序不挂载镜像，不启动虚拟机，不连接远程主机。扫描和分段检查无法替代全盘完整性鉴定。

## 从源码构建

在仓库根目录使用 Windows x64 Rust MSVC 工具链、Visual Studio C++ 构建工具和 Windows SDK。

```powershell
cargo build --release --locked --manifest-path crates/cli/Cargo.toml
cargo test --release --locked --manifest-path crates/cli/Cargo.toml
cargo clippy --release --locked --manifest-path crates/cli/Cargo.toml --all-targets -- -D warnings
```

使用 PowerShell 7 运行 `.\crates\cli\package.ps1` 可将便携包、请求定义和校验文件生成到 `dist\cli-v1.0.0`。

单独构建的程序位于 `crates\cli\target\release\XYZ-SSH-CLI.exe`。项目许可见 [LICENSE](LICENSE)，第三方声明见 [THIRD_PARTY.txt](THIRD_PARTY.txt)。
