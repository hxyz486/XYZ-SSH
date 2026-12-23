# 从源码构建 XYZ-SSH

以下命令在 Windows x64 的 PowerShell 7 中执行。先在仓库根目录打开终端。使用与 1.0.0 构建环境相同的 Python 3.11 x64、Node.js 24 和支持 .NET 8 Windows Desktop 的 .NET SDK。生成安装包还需要 NSIS 3 Unicode。首次还原依赖和下载 WebView2 引导程序时需要联网。

## 准备依赖

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
npm ci
python -m playwright install chromium
```

界面由 `assemble.cjs` 将 xterm.js、样式、图标和脚本打包成一个 HTML 文件。C# 桌面程序使用 WebView2 加载该文件。分析核心由 PyInstaller 打包，主程序通过标准输入输出与它通信。

## 测试

```powershell
npm test
python -B -X utf8 -m unittest discover -s analysis/tests
python -B -X utf8 -m unittest discover -s analysis/site
python -B -X utf8 -m unittest discover -s analysis/viewer/tests
dotnet run --project analysis/tests/archive/ArchiveTests.csproj -c Release
python -B -X utf8 tests/article_demo.py
```

界面测试使用模拟数据。最后一条命令在 `build/article` 中生成演示截图。SSH 集成测试只使用本机回环地址和临时测试目录。标准测试无需私人配置、服务器或检材。

## 发布 Windows 版

```powershell
.\publish.ps1
python -B -X utf8 analysis/tests/integration.py
.\build-setup.ps1 -SkipPublish -MakeNSIS 'C:\Program Files (x86)\NSIS\makensis.exe'
Get-FileHash -LiteralPath '.\dist\XYZ-SSH-Setup-1.0.0-x64.exe' -Algorithm SHA256
```

请将 `-MakeNSIS` 改成本机的可执行文件路径。若 `makensis.exe` 已在 PATH 中，可省略这个参数。构建脚本从微软下载 WebView2 引导程序并检查签名。首次发布请完整执行 `publish.ps1`，它会创建 `build/release` 和文件清单。安装包与对应的 SHA-256 文件保存在 `dist`。

若要验证本机双会话、归档和重启复用，可在完成正式构建后执行以下命令。测试宿主单独存放在 `build/native-test`。

```powershell
.\publish.ps1 -NativeTest -FrontendOnly
python -B -X utf8 analysis/tests/native.py
```

## 目录

| 目录 | 用途 |
| --- | --- |
| `src`、`analysis/ui` | 连接和终端界面、分析视图、数据库和报告 |
| `analysis/host` | Windows 主程序、本机配置、归档和文件对话框 |
| `analysis`、`analysis/site`、`analysis/viewer` | SSH、SFTP、只读分析和数据预览 |
| `tests`、`analysis/tests` | 界面、核心与集成测试 |
| `installer`、`assets` | NSIS 安装向导和图标资源 |

开发用的磁盘镜像适配器 `analysis/sources.py` 不会打入桌面程序。需要单独使用这个适配器时可安装 `dissect.evidence`、`dissect.volume`、`dissect.extfs`、`dissect.xfs`。额外的 MySQL 和 PostgreSQL 实例测试需要 `psutil` 及各自的数据库工具。
