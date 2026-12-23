# XYZ-SSH

**Windows x64 上的 SSH 客户端与服务器取证分析工具**

[下载 1.0.0 安装包](https://github.com/hxyz486/XYZ-SSH/releases/download/v1.0.0/XYZ-SSH-Setup-1.0.0-x64.exe) · [版本与校验文件](https://github.com/hxyz486/XYZ-SSH/releases/tag/v1.0.0) · [使用说明](XYZ-SSH%20使用说明.md) · [构建指南](docs/BUILD.md) · [AGPL-3.0-only](LICENSE)

![XYZ-SSH 海报。查登录账号、核对来源 IP、还原时间线](docs/images/poster.png)

连接已获授权的 Linux 服务器后，XYZ-SSH 通过 SFTP 读取部署文件和日志。你可以从一条分析结果回到对应文件，查阅数据库记录，再把选中的行连同出处写进报告。

## 三步上手

1. 从 [Releases](https://github.com/hxyz486/XYZ-SSH/releases/latest) 下载 `XYZ-SSH-Setup-1.0.0-x64.exe`。选择当前用户能写入的独立目录。程序需要 Windows 10/11 x64 和 Edge WebView2，缺少 WebView2 时安装向导会提示安装。
2. 选择已有连接或新建 SSH 连接，首次登录时核对主机公钥指纹。新连接默认开启深入只读分析。使用磁盘镜像练习时，先在隔离环境中准备可连接的工作副本。
3. 从左侧「基础信息」开始，展开条目核对文件路径与判断依据。需要引用的表格记录请勾选后加入报告，并在关闭标签前导出。

## 示例 · 追踪一笔退款订单

以下截图来自[模拟商城](tests/article_demo.py)，可在本机离线生成。数据库里有 120 条订单、120 条出库记录、2 个业务账号和一张空表。

![SSH 连接后的站点、业务表和系统信息](docs/images/overview.png)

进入「数据库」，将范围切到「当前库」，搜索 `DD-202612-00103`。订单表和出库表各有一条结果。点中结果即可跳到对应页。

![跨表搜索订单号](docs/images/search.png)

出库记录的主键是 903，更新时间为 14:05。订单记录的主键是 603，退款状态的更新时间为 15:40。两者相差 95 分钟。要确认快递是否揽收，还需核对物流记录。

<details>
<summary>查看命中行与导出报告</summary>

![出库表第 3 页的命中行](docs/images/row.png)

![保留两条记录、来源和分析说明](docs/images/report.png)

</details>

## 可以查看什么

| 分析项目 | 内容 |
| --- | --- |
| 基础信息 | 系统版本、内核、时区、服务端口及对应的配置或日志 |
| 网站与应用 | 站点目录、入口文件、框架版本、算法标记、业务账号角色与可复核的登录事件 |
| 数据库 | 在线 MySQL、PostgreSQL，以及可识别的 SQLite、SQL 备份和部分物理表。支持分页、普通与正则搜索、隐藏空表和 CSV/JSON 导出 |
| 容器与多机 | Docker 端口映射、挂载及启动记录，PVE 节点与来宾配置，多台 SSH 主机横向对照 |
| 远程文件 | 独立 SFTP 页面，按文件名或内容搜索，预览、编辑、上传、下载及哈希计算 |
| 分析报告 | 自动保存分析快照，手动选择数据库行并导出 Markdown 或 JSON |

## 使用边界

- 请仅连接有权访问的服务器。SSH 登录可能留下日志。上传、保存编辑、执行终端命令或启动服务会改变目标环境，请保护好原始检材。
- 站点配置只能说明部署线索，无法证明服务可达。算法标记也无法证明某个字段的实际处理方式。软件不会代为登录网站或还原网站密码。
- 物理表预览受文件布局和权限限制，不重放事务日志。遇到空结果，先检查分析范围、读取提示和数据库状态。
- 分析快照保存在安装目录旁的 `分析数据` 文件夹中。报告可能包含业务原文。提交 [Issue](https://github.com/hxyz486/XYZ-SSH/issues) 时，请使用模拟数据，不要附上真实检材、连接配置、密钥或原始报告。

## 许可证

Copyright © 2026 hxyz486

XYZ-SSH 源码采用 **GNU Affero General Public License 第 3 版（仅此版本）**，SPDX 标识为 `AGPL-3.0-only`。详见 [LICENSE](LICENSE)。第三方组件沿用各自的许可证。
