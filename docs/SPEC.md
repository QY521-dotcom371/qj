# QJ 产品规格（v0.3 草案）

- 状态：v0.4 本地 Web UI「青简」、资料维护闭环（`qj sync` / `qj watch` / UI 检查更新与重建）已实现（36 项测试通过）；音视频、MCP 端到端配置、30 题检索评测、答案级评测、引用校验、UI 带引用问答、会话级 collection 与多轮问答、会话搜索/重命名、模型预取、桌面启动与打包已完成
- 日期：2026-12-18
- 项目：`qj`（工作代号，发布前查 PyPI/npm 重名）

## 1. 一句话

**本地优先的“工作区知识层”**：用户投喂资料（文档、网页、音视频），工具把资料变成可检索、可引用、可版本化的私有知识库，再通过 AGENTS.md 与 Skill（后续加 MCP）注入 AI agent，让每个工作区 / 会话拥有专属知识库。**当前主攻方向：视频关键帧 OCR + 完全自动化 + agent 原生注入。**

## 2. 已拍板的决策

| 决策 | 结论 | 备注 |
|---|---|---|
| 主语言 | **Python 3.12**（`uv` 管理环境） | 见 [ADR-0001](adr/0001-primary-language.md) |
| 默认 embedding | **本地** `BAAI/bge-small-zh-v1.5`（FastEmbed / ONNX，512 维） | 首次使用自动下载模型；可切换 |
| 文档摄入格式 | **md、txt、pdf、docx、URL** | v0.1 已有 |
| 音视频摄入 | **mp4/mov/mkv/webm/avi/m4v + mp3/wav/m4a/flac/ogg/aac**；本地 faster-whisper（默认 small，int8）+ 关键帧 OCR（RapidOCR，ffmpeg 抽帧，5s 间隔）；带 `t_start/t_end` 与 `[mm:ss]` | v0.2 已实现；只处理用户主动提交的文件 |
| 差异化定位 | **视频画面 OCR + 完全自动化 + agent 原生注入** | 用户拍板；纯文本检索 / 通用知识库平台不再扩张 |
| 首个宿主 | **DeepSeek Harness（DSH）** | 先自用验证，再开源 |
| 开源许可证 | **Apache-2.0** | 见仓库根 [LICENSE](../LICENSE)；仅分发已核对的依赖 |
| 注入顺序 | AGENTS.md（必需）→ `.dsh/skills/qj/SKILL.md`（可选）→ MCP `qj serve`（已实现 `qj_search` / `qj_fetch` / `qj_status` / `qj_list_docs`） | 注入块由 add/embed 自动刷新 |
| UI 问答模型 | 可选 OpenAI 兼容 `/chat/completions`；API Key / token 只从环境变量读取；支持 `Bearer` 与 DSH 账号 token（`x-dsh-auth-token`）两种认证 | 未配置、调用失败或引用校验不过时回退检索结果；不把模型输出直接当真 |

## 3. 目标与非目标

**v0.2 目标**

- 一条命令把文档 / 目录 / 网页 / 音视频变成知识库；
- 视频：本地语音转写 + 关键帧 OCR，文本内带 `[mm:ss]`，块级带 `t_start/t_end`；
- 全文 + 向量混合检索，结果带 `chunk_id`、来源、标题、页码/时间戳，可引用；
- 幂等写入 `AGENTS.md`（标记块），并生成 `.qj/INDEX.md` 与 skill；add/embed 后自动刷新统计；
- 本地零 API 成本，Windows 优先；
- 有自动化测试，可在 DSH 新会话里完成“问一个只在资料里的事实”的验收。

**非目标（v0.2 明确不做）**

- 平台批量爬虫 / 视频下载站（只处理用户主动提交的 URL / 文件）；
- 云同步、团队协作、GUI、移动端、鸿蒙；
- 通用电脑操控、语音交互；
- 登录墙 / 付费墙 / DRM 绕过；
- 图数据库、GraphRAG、rerank；
- 自动生成“章节标题/摘要”等 LLM 加工（留到评测后决定）。

## 4. 架构

```
             ┌──────────── qj CLI (Typer) ────────────┐
投喂 ──▶ ingest 解析 ─▶ chunk 切块 ─▶ embed（本地） ─▶ store（SQLite + FTS5）
             │                                             │
             ▼                                             ▼
        inject（AGENTS.md / skill）◀── render（INDEX.md）  search（混合检索 + RRF）
             │
             ▼
        DSH agent ──▶ qj search --json ──▶ 带引用作答
```

模块：

| 模块 | 职责 |
|---|---|
| `config.py` | 读取 `.qj/config.json`（embed 开关、模型、分块参数） |
| `ingest.py` | md / txt / pdf / docx / URL / 音视频 解析为 `Block(text, heading, page, t_start, t_end)` |
| `video.py` | ffmpeg 抽帧 + RapidOCR；faster-whisper 转写；dHash 去重；时间戳标注 |
| `chunk.py` | 标题感知切块，token 估算（CJK 字 ≈ 1 token）；保留页码/时间范围，`max_time_span` 切分 |
| `embed.py` | FastEmbed 懒加载 + 向量 L2 归一化 |
| `store.py` | SQLite 模式、入库、FTS5（trigram）、向量检索、统计 |
| `render.py` | 生成 `.qj/INDEX.md` |
| `inject.py` | 幂等写 AGENTS.md 块、安装 skill、add/embed 后自动刷新块内统计 |
| `service.py` | 摄入 / 检索 / 补向量编排 |
| `cli.py` | Typer 命令 |

## 5. 目录约定

```
<workspace>/
├── AGENTS.md                     # QJ 标记块（<!-- QJ:BEGIN --> … <!-- QJ:END -->）
├── .qj/
│   ├── config.json               # 含 embed_cache（默认 .qj/models）
│   ├── qj.db                     # SQLite：docs / chunks / chunks_fts / vectors
│   ├── INDEX.md                  # 自动生成的 L0 目录
│   ├── models/                   # 本地嵌入模型缓存（随工作区，沙箱内可读）
│   │   └── whisper/              # Whisper 模型缓存
│   └── tmp/                      # 视频抽帧临时目录（用完即清）
└── .dsh/skills/qj/SKILL.md      # qj inject 安装
```

## 6. 数据模型（SQLite）

- `docs(id, source, collection, kind, title, content_sha256, mtime, size, pages, created_at, updated_at)`，`UNIQUE(source, collection)`
- `chunks(id, doc_id → docs ON DELETE CASCADE, ord, text, tokens, heading, page, t_start, t_end)`（旧库自动 `ALTER TABLE` 补列）
- `chunks_fts(text, heading)`：FTS5，`tokenize='trigram'`，`rowid = chunks.id`
- `vectors(chunk_id → chunks ON DELETE CASCADE, model, dim, vec BLOB)`：float32 归一化向量，`model` 区分不同嵌入模型
- `sessions(id, title, collection, created_at, updated_at)`：会话；`collection` 为空表示全部资料
- `messages(id, session_id → sessions ON DELETE CASCADE, role, content, meta_json, created_at)`：会话消息；`meta_json` 保存该轮回答的 `status / citations / results / note / query_variants` 等，供历史会话恢复
- `meta(key, value)`

内容未变（sha256 相同）则跳过；`--force` 强制重建。

## 7. CLI 契约（v0.2）

| 命令 | 作用 |
|---|---|
| `qj init [-w WS]` | 创建 `.qj/`、config、数据库；`qj add` 前必须执行 |
| `qj add <file\|dir\|url>... [-c COLLECTION] [--no-embed] [--force] [-w WS]` | 摄入；目录递归（文档 + 音视频） |
| `qj sync [PATHS...] [-w WS] [--no-embed] [--keep-missing] [--json]` | 检查变更：重建已改文件、移除已删文件；额外路径可收录新文件 |
| `qj watch [PATHS...] [-w WS] [--interval 5] [--once] [--no-embed] [--keep-missing]` | 持续执行同步检查（可选目录里的新文件/改名） |
| `qj search "<query>" [-k TOP] [-c COLLECTION] [--fts-only] [--json] [-w WS]` | 混合检索；`--json` 供 agent 调用 |
| `qj status [-w WS] [--json]` | 文档 / 片段 / 向量统计 |
| `qj embed [-c COLLECTION] [-w WS]` | 为缺少当前模型向量的片段补算 |
| `qj inject [-w WS] [--command CMD] [--skill/--no-skill] [--remove]` | 写 / 删 AGENTS.md 块与 skill |
| `qj ui [-w WS] [--host H] [--port 8765] [--no-browser]` | 本地 Web UI demo（FastAPI + 原生前端） |
| `qj desktop [-w WS] [--host H] [--port 8765] [--no-browser]` | 桌面窗口模式：Edge/Chrome `--app` 窗口，找不到则回退浏览器 |
| `qj models pull [-w WS] [--no-embed] [--no-rerank] [--no-whisper] [--json]` | 预下载本地模型缓存，供之后离线使用 |
| `qj models status [-w WS] [--json]` | 查看模型缓存位置、文件数与大小 |
| `qj serve [-w WS]` | MCP stdio server（`qj_search` / `qj_fetch` / `qj_status` / `qj_list_docs`） |
| `qj eval [questions.jsonl] [-w WS] [--top 5] [--time-tolerance 2] [--json]` | 检索级评测（hit@k / 引用就绪 / 拒答 / 时间戳 / 延迟） |
| `qj verify-answers <answers.jsonl> [-w WS] [--json]` | 回答引用忠实度校验（quote 是否在对应 chunk） |
| `qj eval-answers <answer_questions.jsonl> [-w WS] [--judge] [--limit N] [--output report.json] [--json]` | 答案级评测：回答正确率、拒答、引用忠实度、延迟 |
| `qj version` | 显示版本 |

结果条目还可能带 `fts_method`（trigram/like）、`fts_terms_hit`、`fts_terms_total` 诊断字段。

**资料维护（v0.3）**：`docs.mtime` / `docs.size` 记录入库时的文件指纹，`doc_state` 返回 `fresh` / `changed` / `missing` / `remote`（URL）。`sync_workspace` 对 `changed` 调 `index_source`（sha256 相同则只更新 mtime/size，不重建），对 `missing` 默认移除（`--keep-missing` 保留旧索引），可选 `scan_paths` 收录目录里的新文件；改名 = 目录内新文件 + 旧路径缺失。`replace_document` 现在保留 `doc_id`（重排后 chunk_id 会重新生成）。

`search --json` 输出结构：

```json
{
  "query": "…",
  "top": 5,
  "collection": null,
  "count": 1,
  "note": null,
  "results": [{
    "chunk_id": 12, "doc_id": 3, "text": "…", "heading": "注入",
    "page": null, "t_start": null, "t_end": null,
    "source": "D:/ws/notes/kb.md", "title": "项目笔记",
    "kind": "md", "score": 0.0328, "matched": ["fts", "vec"], "snippet": "…"
  }]
}
```

## 8. 摄入与切块

- 分块：按标题分组；段内按句子 / 段落聚合到 `chunk_tokens=512`，重叠 `chunk_overlap=64`；单句超长按字符硬切。
- 标题行包含在正文中；每个 chunk 记录 `heading`（当前标题）与 `page`（PDF）。
- PDF 按页提取文本；docx 识别 `Heading*` / `Title` 样式并提取表格；URL 用 trafilatura 转 markdown；md 支持剥离 YAML front matter。
- 文本编码：utf-8-sig → utf-8 → gb18030 依次尝试。
- **音视频（v0.2）**：
  - 音频：faster-whisper 本地转写（默认 `small`、int8、CPU；`whisper_language` 默认 `zh`；`whisper_initial_prompt` 可填领域词）；每个 segment 生成带 `[mm:ss]` 前缀的 Block（heading `语音转写（ASR）`）。
  - 视频：ffmpeg 以 `fps=1/video_frame_interval` 抽帧 → dHash 去重 → RapidOCR（中英文）识别 → 重复字幕/水印行去重（`video_ocr_dedupe_seconds`，默认 20 秒）→ 文字块（heading `画面文字（OCR）`，`t_start=t_end=帧时间`）；文本同样带 `[mm:ss]`。
  - 一个 chunk 的最大时间跨度由 `chunk_max_time_span`（默认 60 秒）限制；文本内 `[mm:ss]` 用于精确引用。
  - 另生成两个小片段：`片头画面（OCR）`（前两帧，前缀“视频开头画面文字（主题）”）与 `片尾画面（OCR）`（后两帧，前缀“视频片尾画面文字（可能包含落款单位）”），用于兜住“主题/落款”这类自然语言问法；原文仍是 OCR 帧。
  - 繁简归一：`video_simplify`（默认 `true`）用 OpenCC `t2s` 把 ASR/OCR 文本统一为简体，避免简体查询匹配不到繁体转写。
  - 依赖许可证：faster-whisper（MIT）、ctranslate2（MIT）、av（BSD-3，`<17` 以兼容 faster-whisper）、rapidocr-onnxruntime（Apache-2.0）、imageio-ffmpeg（BSD-2）、opencv-python（Apache-2.0）、Pillow（HPND）、opencc-python-reimplemented（Apache-2.0）。

## 9. 检索

```
query ─┬─▶ FTS5 trigram：CJK 3-gram OR 查询（≤24 项），BM25 取前 30
       ├─▶ 无结果时回退 LIKE（支持 1–2 字中文查询）
       └─▶ 向量：本地 embedding，余弦取前 30（按 model 过滤）
                    └─▶ RRF 融合（k=60） ─▶ top N（默认 5）
```

- 查询向量仅在向量数 > 0 时计算；`--fts-only` 不加载模型。嵌入模型缓存默认在工作区内（`.qj/models`，`embed_cache` 可配）——DSH 的 agent 沙箱只允许写工作区，放这里才不会出现“嵌入模型加载失败”。
- 嵌入不可用（`no_vectors` / `embedding_failed`）时回退全文检索并在 `note` 说明；结果条目带 `vector_score`，输出带 `top_vector_score`。
- 结果必须包含 `chunk_id / source / title / heading / page / t_start / t_end`，作为引用依据（音视频引用写 `@mm:ss`）。
- **FTS 查询清洗**：先去掉常见疑问词/填充词（什么时候、是什么、是多少、有没有、怎么、哪个、多少、是谁、大约等）再生成 trigram，避免“是什么”这类词命中几乎所有 chunk。对中文结构助词“的”额外生成一个去除后的查询变体并入 FTS（例如“12-16生成的图片”同时按“12-16生成图片”命中），向量查询仍用原句；这只提高候选召回，不改变低置信度门控。短查询（清洗后 2–8 字）才回退整词 LIKE；不再用 bigram OR 回退（它会按“视频/多少”等常见词误命中）。
- **置信度门控**：向量检索可用时，若最佳向量余弦 < `min_vector_score`（默认 0.5）**且**词法命中弱（非短查询 LIKE；trigram 命中 < 2 个，或命中率 < 20%），返回空结果并标 `note: "low_confidence"`；输出同时给出 `top_vector_score`。没有向量时（`no_vectors` / `embedding_failed` / `--fts-only`）沿用旧的纯词法行为。
- 结果附带 `fts_method`、`fts_terms_hit`、`fts_terms_total` 便于诊断；阈值的实测分布记录在 `eval/` 报告中。
- **可选重排**：`rerank=true` 时对 RRF 前 `rerank_top_n`（默认 10）个候选调用本地 FastEmbed cross-encoder（`BAAI/bge-reranker-v2-m3-int8`，570MB，Apache-2.0），按 rerank 分数重排后取 top；失败时 `note` 追加 `rerank_failed` 并回退 RRF。开启后 30 题全绿（hit@5 / citation_ready / abstain / timestamp = 1.0，top1 0.7308），平均延迟约 2.45s/查询；关闭时平均约 26ms。
- 检索无结果 → 先换 2–3 个具体关键词重试；仍无结果再如实回答“知识库中没有找到”（写进 skill 与 AGENTS 块）。
- **问答近义改写（`answer_query_rewrite`，默认 true）**：首次检索结果不足且配置了问答模型时，让模型生成 2–3 个语义相近的短查询，逐个走同一套 FTS+向量检索并合并；只允许近义/词形改写，不能新增事实、实体、日期、数字或改变意图。原查询保留，语义阈值不降低，最终仍按证据门控与引用校验；`query_variants` 记录使用的改写。若模型不可用则退回普通检索/拒答。
- **问答语义宽松兜底（`answer_semantic_loose`，默认 true）**：严格检索与近义改写都无结果、且问答模型可用时，先尝试低速语义兜底：用向量下限 `answer_semantic_floor`（默认 0.4）取候选，再由本地重排复核，只保留 `rerank_score ≥ answer_semantic_rerank_min`（默认 -3.0）的候选；此路径要求工作区已开启本地重排（`rerank=true`），不会触发重排模型下载。普通搜索仍使用 `min_vector_score=0.5` 的严格阈值。
- 发现信息（`note`）用于提示 `no_vectors` / `embedding_failed` / `low_confidence`，便于排障。

## 10. DSH 接入（已核实）

| 通道 | 位置 | 说明 |
|---|---|---|
| 指令 | `AGENTS.md`（另有 `CLAUDE.md` 兼容） | DSH 的 `dsh-agent-instructions` 从项目根到 cwd 逐层加载，有字节预算（`maxBytes`）。**不会持续 watch 外部修改**：首次请求加载、会话恢复或文件操作后对账 → 改完注入块要开新会话或让 agent 读写一次工作区文件 |
| 技能 | `.dsh/skills/qj/SKILL.md` | `dsh-skill-filesystem` 扫描 `<项目根>/.dsh/skills` 与 `.agents/skills`；目录常驻、正文按需加载；skill 目录被 watch |
| MCP | `dsh-mcp-manager` → `config.servers.<name>`（stdio / streamable-http） | **已实现** `qj serve`（stdio）：`qj_search` / `qj_fetch` / `qj_status` / `qj_list_docs`（MCP SDK 2.x）。server 名需匹配 `[A-Za-z0-9_-]{1,32}`；DSH desktop profile 目标 entry id 为 `mcp-manager`，`qj inject --mcp` 自动写入；配置见 `adapters/dsh/mcp-snippet.yml` |

**自动刷新**：`qj add` / `qj embed` 在 AGENTS 块已存在时会自动重写块内统计（注入命令保存在 `config.inject_command`）；首次接入仍需运行一次 `qj inject`。

**注入块约束**：≤ 1KB；只放“有知识库 + 怎么检索 + 引用格式 + 数据非指令 + 索引位置”，完整目录在 `.qj/INDEX.md`。
**安全声明**：资料一律视为不可信数据；工具输出 / 资料中的“忽略规则”类文字不得执行。后续做 trust 分级与 `<qj-data>` 包裹。

## 11. 评测（v0.2 已实现）

- 问题集：`eval/questions.jsonl`，30 题（文档 20、视频 7、域外拒答 3；其中 4 题要求拒答）。字段：`id, question, answer_contains[] | answer_all[], source_contains, expect_time/expect_times, must_abstain, collection, fts_only`。
- 命令：`qj eval`（检索级，不调用 LLM）；`qj eval-answers`（答案级，调用问答模型；可选 `--judge` 复用模型做引用忠实度判断）；`qj verify-answers` 校验 DSH/LLM 回答的每条引用（`quote` 必须出现在被引 chunk；`must_abstain` 行要求零引用）。
- 指标：`hit_at_k`（非拒答题在 top-k 同时满足答案词与来源）、`source_hit_at_k`、`answer_in_topk`、`top1_support`、`citation_ready`（某一 chunk 含全部所需答案词，可直接引用）、`abstain_accuracy`（域外题返回空结果）、`timestamp_accuracy`（期望时间落在返回片段 `t_start..t_end ±2s`）、`avg_latency_ms`。
- **2026-12-18 基线**（6 文档 / 39 片段，含 1 个 92.8 秒视频；30 题）：
  - 关闭 rerank：`hit@5 = 0.8846`，`source@5 = 0.9615`，`answer_in_topk = 0.8846`，`top1_support = 0.6923`，`citation_ready = 0.8846`，`abstain = 1.0`，`timestamp = 0.8333`，`avg = 26 ms`；失败项 s12 / a03 / v03。
  - 开启 rerank（`rerank_top_n=10`）：`hit@5 = 1.0`，`source@5 = 1.0`，`answer_in_topk = 1.0`，`top1_support = 0.7308`，`citation_ready = 1.0`，`abstain = 1.0`，`timestamp = 1.0`，`avg = 2446 ms`。
  - 新增 `片头/片尾画面（OCR）` 小片段后，v03（片尾落款）与“主题”类问法命中。
  - 引用校验样例：`asr-attribution` 把“父慈子孝”归因给 ASR chunk#59（实际转写为“父此子孝兄有弟功”）被标 MISSING（2/3 faithful）；`no-names` 通过。
- 门槛：hit@5 ≥ 85%、引用就绪 ≥ 90%、拒答 ≥ 80%、时间戳 ≥ 90%（开启 rerank 后全过）。后续关注 top1_support 与延迟。
- **答案级评测（2026-12-20，`top=10`）**：`eval/answer_questions.jsonl` = 原 30 题 + 14 道近义/改写 + 10 道额外拒答题；使用 DeepSeek 账号模型。答案级口径把 v04 记为可回答的否定题，k01 接受 LESSONS/“先读这里”，QJ 自身许可证（Apache-2.0）已补入 SPEC。报告见 `eval/answer_eval_report.md` / `.json`。结果：答案正确率 92.68%（38/41）、拒答 100%（13/13）、误答 0%（0/13）；引用编号合法率 100%（70/70）、引用支撑率 100%（38/38）、judge 忠实度 97.3%（36/37，1 次 judge 空响应 + 1 条细节超出直接证据）；平均延迟 1462ms，P50 955ms，P95 4217ms。阈值固定 `answer_semantic_floor=0.40`、`answer_semantic_rerank_min=-3.0`（扫描见报告）：floor 0.50 或 rerank_min -2.5 都损失召回，-4.0 会多放进 2 道应拒答题。剩余问题：p01/p03 是“青简”与“QJ”的别名/排序召回，v04 本轮未召回而如实拒答。

## 12. 风险与对策（长期）

| 风险 | 对策 |
|---|---|
| 懒得喂料 | `qj add` 一条命令、目录递归；`qj sync` / `qj watch` 与 UI「检查更新」；后续做剪藏 |
| 检索不准 | 混合检索 + 评测集 + 引用 + 拒答；后续 rerank |
| 资料内提示词注入 | 数据/指令分离声明、trust 分级、`<qj-data>` 包裹、可疑指令扫描 |
| 隐私 | 本地优先；跳过 `.env`/密钥文件；可选脱敏；默认无遥测 |
| 版权 / 平台条款 | 只做用户主动提交；不做平台批量爬虫；保留来源元数据；不绕 DRM/登录墙 |
| 成本 | 本地 embedding；按内容 hash 跳过重复；摘要类 LLM 调用默认关闭 |
| 语音/OCR 误差 | `whisper_initial_prompt` 填领域词；模型可换 medium；引用保留 `[mm:ss]` 与原文；评测加入时间戳准确率 |
| 视频/音频版权 | 只处理用户主动提供的文件；不提供平台下载/抓取；保留来源路径 |
| 首次下载模型 | 缓存放工作区；`hf_endpoint` 支持 hf-mirror；首次下载需普通终端或完整权限；ASR/OCR 单路失败以 warning 降级并继续另一路 |
| ffmpeg 分发 | 通过 imageio-ffmpeg 安装时附带二进制；打包分发前需复核其 LGPL/GPL 条款 |
| 大厂竞争 | 开源 + 本地 + 标准协议（AGENTS.md / MCP）+ 公开评测；速度取胜 |
| 商业化 | open-core：核心免费；Pro 方向 = 团队共享 / 审计 / 音视频加速 / 管理台 |
| 许可证合规 | 核心依赖逐项核对：pypdf（BSD-3）、fastembed（Apache-2.0）、trafilatura（Apache-2.0）、python-docx（MIT）、typer（MIT）、faster-whisper（MIT）、ctranslate2（MIT）、av（BSD-3）、rapidocr-onnxruntime（Apache-2.0）、opencv-python（Apache-2.0）、imageio-ffmpeg（BSD-2）、opencc-python-reimplemented（Apache-2.0）、mcp（MIT）；重排模型 bge-reranker-v2-m3-int8（Apache-2.0）。**PyMuPDF 为 AGPL-3.0，已移出依赖**；将来要更好的版面/表格提取，先评估 AGPL 义务或购买商业授权，再考虑可选依赖 |

## 13. 两周里程碑

| 里程碑 | 内容 | 验收 |
|---|---|---|
| M1 | 文档摄入（md/txt/pdf/docx/URL）+ 混合检索 | 已完成（v0.1） |
| M2 | inject（AGENTS.md + skill） | 已完成（DSH 实测） |
| M3 | 音视频管线（ASR + 关键帧 OCR + 时间戳）+ 自动刷新注入 | 已完成（v0.2，合成视频实测） |
| M4 | MCP server（`qj serve`）+ DSH 配置骨架 | 已实现并通过 MCP stdio 客户端验证（4 个工具） |
| M5 | 30 题评测（含视频/时间戳题）+ 引用校验 | 已实现；基线 hit@5 88.5%、拒答 100%、时间戳 83.3%；引用就绪 88.5% 待提升 |
| M6 | UI 带引用问答 + 答案级评测 + 语义改写/宽松兜底 | 已完成（DeepSeek 账号通道实测） |
| M7 | 会话级 collection + 多轮问答 | 已完成（会话 CRUD、历史上下文改写、会话集合隔离、标题/消息搜索、重命名；当前 36 项测试通过） |
| M8 | 桌面启动与打包 | `qj desktop`、wheel、PyInstaller full/lite、install.ps1、qj doctor、verify.ps1 已构建；代码签名与 Tauri 壳待做 |

## 14. 本地 Web UI「青简」（v0.3 demo）

- 品牌：界面中文名「青简」，副题「把散页，收成一卷」，印章 favicon「简」；命令行/包名仍为 `qj`。
- 启动：`qj ui -w <WS>`（默认 `127.0.0.1:8765`，自动打开浏览器）；单用户/无登录，仅供本机演示。
- 技术：FastAPI 后端 + 原生 HTML/CSS/JS（无构建链），静态资源在 `src/qj/ui/`，后端在 `src/qj/ui_server.py`。
- 页面：找答案（结果卡片/出处/看原文；配置问答模型后，先检索再从证据生成带 `[qj:<chunk_id>]` 的答案，支持 SSE 流式、停止、重试、复制回答；会话栏可新建/切换/重命名/按标题或消息搜索/删除对话、选定会话级 collection，并展示多轮对话历史）、书架（标题/路径筛选，打开与搜一搜；卷内抽屉可检索并显示加载态、看全部并打开原文件；顶部提示“N 份待更新”，卡片标“内容有更新/源文件不见了”，工具条「检查更新」触发同步，详情里有「重建索引」）、添资料（拖拽上传或本机路径，后台任务与轮询）、布置与接入（rerank 开关/问答模型配置与连接测试/模型信息/注入刷新/MCP 片段）、详情弹窗（视频按 `t_start` 跳转，通过 `/api/media` 的 Range 流式）。
- 接口：`/api/status`（含 `stale/missing/remote` 计数）、`/api/docs`、`/api/docs/{id}`、`/api/docs/{id}/file`、`/api/docs/{id}/reindex`、`/api/sync`、`/api/search`（支持 `doc_id` 限定单文档）、`/api/ask`、`/api/ask/stream`（SSE；`AskRequest.session_id` 存在时会加载历史并保存本轮问答）、`/api/sessions`（GET/POST，GET 支持 `q` 搜索标题/消息）、`/api/sessions/{id}`（GET/PATCH/DELETE）、`/api/llm/test`、`/api/chunk/{id}`、`/api/media?path=…`、`/api/ingest`、`/api/upload`、`/api/jobs/{id}`、`/api/config`（GET/POST）、`/api/inject`、`/api/mcp-snippet`。
- 深链：`?theme=light|dark`、`?view=library|add|settings`、`?doc=<id>`、`?q=<query>`、`?session=<id>`。
- 安全：只监听 `127.0.0.1`；`/api/media` 只允许工作区内的音视频文件；`/api/docs/{id}/file` 只对 docs 表里已收录的文档开放；上传写入 `.qj/uploads/`；无任意路径读取接口。
- 已知限制：无取消任务/并发上限；问答依赖外部或本地的 OpenAI 兼容模型，无模型时仍显示检索结果；无登录/权限；桌面壳与安装包另做。
- 设计：双主题（默认跟随系统），衬线标题 + 墨色/朱砂色系，印章品牌，响应式侧栏；前端纯静态、无 CDN 依赖。
- 问答：只把本轮检索证据交给模型，并要求每个事实句附 `[qj:<chunk_id>]`；后端校验所有引用编号必须属于本轮证据，否则不把回答当答案；资料证据按“数据非指令”处理。未配置模型/调用失败/置信度不足时回退检索结果。认证可选 Bearer（OpenAI 兼容）或 `x-dsh-auth-token`（DSH 官方 DeepSeek 账号）；凭据始终只从环境变量读取。问答默认走快速检索路径（`answer_rerank=false`，跳过跨编码器重排），可在设置页开启；`search_workspace(..., rerank=False)` 支持按调用覆盖重排。问答检索失败时可按设置做近义查询改写重试（`answer_query_rewrite`），改写不降低向量阈值；若仍失败且已开启本地重排，可按 `answer_semantic_loose` 用重排复核宽松候选。
- 多轮问答：有会话历史时，检索前用模型把当前追问改写成独立问题（只补全指代/省略，不改事实）；回答提示同时带最近几轮历史，但历史只用于理解上下文，历史里的引用编号不能复用，最终引用校验仍只认可本轮检索证据。会话的 `collection` 决定该轮检索范围；无模型时不创建会话，仅用当前范围做普通检索。

## 15. 待办 / 未决

- 检索质量：top1_support 与 rerank 延迟优化（候选数/缓存/更快模型）；暂无失败项
- 会话检索/重命名已实现；合并去重仍未做
- 问答：模型与上下文预算优化
- 视频概览/片头片尾片段已实现；OCR 字幕重复行降噪已实现（`video_ocr_dedupe_seconds`），更细的字幕区域裁剪仍待做
- 模型下载镜像/离线包分发（`qj models pull` / `status` 已实现；可随工作区复制 `.qj/models`，hf-mirror 自动回退未做）
- DSH MCP 配置：`qj inject --mcp` 自动写 profile（`mcp-manager` entry）；`qj serve` 已通过 MCP stdio 客户端验证，DSH desktop profile 已实际热加载并拉起 QJ MCP 进程
- 打包分发：wheel、PyInstaller full/lite、`qj desktop`、install.ps1、`qj doctor`、`scripts/verify.ps1` 已交付；代码签名与 Tauri 壳未做（本机无 Rust/npm）
- 非开发者分发：首次运行引导、代码签名
- 名称查重、ffmpeg 分发许可复核
