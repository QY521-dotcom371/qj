# ADR-0001 主语言：Python 3.12（核心）+ 语言中立契约

- 状态：已接受
- 日期：2026-12-18

## 背景

qj 是本地优先的工作区知识库：解析 pdf/docx/网页、切块、本地 embedding、SQLite 检索、注入 AGENTS.md/skill、后续接 MCP 与音视频。需要决定核心引擎与 CLI 的主语言。

## 决策

- 核心引擎、CLI、MCP server 使用 **Python 3.12**，环境和依赖用 **uv** 管理。
- 对外契约只有两种：
  1. `qj search --json` 及同族 CLI 的 JSON 输出；
  2. 后续的 MCP stdio 工具（`qj_search` / `qj_fetch` / `qj_status`）。
- 宿主适配（AGENTS.md 块、SKILL.md、DSH 配置片段、未来 adapter）是数据文件或薄壳，不含检索逻辑。
- TypeScript 只允许用于界面/宿主壳（DSH 插件 UI、桌面 UI、浏览器扩展），通过这些契约调用内核，不得复制检索逻辑。
- 不引入 Rust/Go 核心：性能热点已在原生库（onnxruntime、sqlite 等）；需要单文件时再评估 sidecar。
- 依赖许可证审核：核心依赖须与 Apache-2.0 兼容；已从依赖中移除 AGPL-3.0 的 PyMuPDF，PDF 解析改用 BSD 许可的 pypdf。
- 音视频依赖：faster-whisper（MIT）、ctranslate2（MIT）、RapidOCR（Apache-2.0）、imageio-ffmpeg（BSD-2，含 ffmpeg 二进制须在打包分发前复核）。**`av` 必须固定 `<17`**：PyAV 19 的 `av.open()` 移除了 faster-whisper 1.2.1 使用的 `metadata_errors` 参数（实测 `av==16.1.0` 可用）。

## 备选方案

| 方案 | 优点 | 不选的原因 |
|---|---|---|
| TypeScript 全栈 | 与 DSH 同栈；npm/桌面壳顺手 | 路线图（音视频/OCR/中文 ASR）的库以 Python 为主；日后仍要写 Python |
| Rust + TS | 单文件、启动快 | 解析/ML 生态需桥接，MVP 时间成本高 |
| Python + TS 壳（最终形态） | 引擎与界面各自最优 | 保留为 v0.5+ 的壳层路线，不阻塞现在 |

## 后果与约束

- 首个宿主 DSH 自带 Python 3.12.14 运行时（`~/.dsh/dsh-runtimes/.../python.exe`）；系统 PATH 上的 `python` 可能是 Windows Store 空壳。**开发与 CI 统一使用 uv 管理的环境**。
- 入口注意 Windows 控制台编码：运行 CLI 时设置 `PYTHONUTF8=1`（或 `-X utf8`）。
- embedding 模型首次下载约 100MB；离线场景先用 `--no-embed` 建全文索引，再 `qj embed` 补算。

## 复核点

- v0.2 引入音视频/OCR 时复核；如果改 Rust sidecar，必须保留 MCP/CLI 契约。
- 如果决定做面向非开发者的商店分发桌面软件，评估 Tauri 壳 + Python sidecar。
- UI demo 采用 FastAPI + 原生 HTML/CSS/JS（无构建链、无 CDN 依赖），随后再考虑 Tauri 桌面壳。
