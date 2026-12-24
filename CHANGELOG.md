# Changelog

## 0.4.1 — 2026-12-23

- 会话栏支持按标题或消息内容搜索历史；会话可重命名。
- 视频 OCR 增加重复字幕/水印行去重（`video_ocr_dedupe_seconds`，默认 20 秒），减少同一行文字在相邻关键帧中反复入库。
- 检索别名与 DSH MCP 配置写入保持幂等；重新构建 0.4.1 的 full/lite exe 与 wheel。

## 0.4.0 — 2026-12-22

### Product

- 会话级 collection 与多轮问答（M7）：会话/消息持久化、会话 REST API、会话栏、历史追问改写；引用仍只来自本轮证据。
- 问答模型的答案级评测与引用校验（`qj eval-answers` / `qj verify-answers`），并完成 54 题回归。
- 本地模型缓存管理：`qj models pull` / `qj models status`，覆盖 embedding、rerank、Whisper；`.qj/models/` 可随工作区拷贝离线使用。
- 检索别名：`青简 → QJ`、`向量模型 → embedding模型`、`开源协议 → 开源许可证` 仅用于检索，不改写问题或答案提示。
- 桌面窗口模式 `qj desktop`（Edge/Chrome `--app`，回退浏览器）。

### DSH / Agent integration

- `qj inject --mcp` 可把 QJ MCP server 写入当前 DSH profile 的 `cordis.patch.yml`（目标 entry id 为 `mcp-manager`），自动备份、标记块管理、支持 `--remove`。
- QJ MCP stdio server 已验证：`qj_search` / `qj_fetch` / `qj_status` / `qj_list_docs`。
- UI 的 MCP 片段与 `adapters/dsh/mcp-snippet.yml` 同步使用真实的 `mcp-manager` entry id。

### Packaging

- 版本号提升到 `0.4.0`。
- PyInstaller 可执行文件构建脚本（onedir / onefile）和 wheel 构建脚本。
- 用户级安装脚本 `packaging/install.ps1`：复制 exe、生成桌面/开始菜单快捷方式、写入安装清单，不删除工作区 `.qj` 数据。
- `qj doctor`：检查工作区、索引、模型缓存、问答凭据和 DSH MCP 块。
- 发布构建默认排除 pytest/测试客户端和 onnxruntime 工具模块；提供完整版与文本精简版 `qj-lite.exe`（不含 OCR/Whisper/PyAV/OpenCV/ffmpeg，约 77 MB）。
- CLI 启动时统一 UTF-8 输出，修复 Windows 控制台/管道下 JSON 含非 GBK 字符（如 `▶`）时崩溃的问题。

## 0.3.0 — 2026-12-20

- 本地 Web UI「青简」：历史与版本式浏览、书架、添资料、问答配置、注入刷新。
- 带引用问答与流式输出，支持停止、重试、复制，引用编号校验。
- 资料同步/重建、视频关键帧 OCR 与 Whisper 转写。
- 30 题检索评测与 54 题答案级评测。
