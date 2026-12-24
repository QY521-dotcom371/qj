# DSH 接入说明

DSH = DeepSeek Harness。qj 通过三个官方入口接入，按稳定性从高到低：

## 1. AGENTS.md 指令注入（已实现）

```powershell
qj inject -w <WS> --command "D:\path\to\qj.exe"
```

- 在 `<WS>/AGENTS.md` 写入 `<!-- QJ:BEGIN -->…<!-- QJ:END -->` 标记块（幂等）。
- DSH `dsh-agent-instructions` 按“项目根 → 会话 cwd”加载 `AGENTS.md` / `CLAUDE.md`，有字节预算。
- DSH 不持续 watch 外部编辑；改完块后开新会话（或让 agent 读写一次工作区文件）才会刷新。
- `qj add` / `qj embed` 在块已存在时会自动刷新块内统计。

## 2. Skill（已实现）

`qj inject` 同时写入 `<WS>/.dsh/skills/qj/SKILL.md`；`dsh-skill-filesystem` 扫描 `<项目根>/.dsh/skills`，目录常驻、正文按需加载，目录被 watch。
项目根 = 最近一个含 `.git` 的祖先目录；没有 `.git` 时用 cwd。

## 3. MCP（已实现 `qj serve`）

`qj serve -w <WS>` 是一个 MCP stdio server，提供 4 个工具：

| 工具 | 作用 |
|---|---|
| `qj_search(query, top=5, collection=None)` | 混合检索，返回带 `chunk_id / source / heading / page / t_start / t_end` 的片段 |
| `qj_fetch(chunk_id)` | 取单个片段全文与元数据 |
| `qj_status()` | 知识库统计 |
| `qj_list_docs()` | 文档列表 |

DSH 的 `dsh-mcp-manager`（桌面/Web profile 里的 entry id 是 `mcp-manager`）通过 `config.servers.<name>` 挂载它，示例见 [mcp-snippet.yml](mcp-snippet.yml)（把 `<QJ_EXE_ABS_PATH>` 换成 venv 里的 `qj.exe`、`<WORKSPACE>` 换成工作区目录）。也可以直接在 Settings 里添加同名服务器（transport = stdio）。

自动写入当前 DSH profile：

```powershell
qj inject -w <WS> --mcp
```

- 写入 `$DSH_PROFILE_DIR/cordis.patch.yml` 的 `QJ:MCP` 标记块，目标 id 为 `mcp-manager`，写入前自动备份；
- 如果 profile 里已有非 QJ 管理的 `mcp` / `mcp-manager` 配置，命令会拒绝覆盖并提示手动合并；
- `qj inject -w <WS> --mcp --remove` 移除 QJ 的 MCP 块；
- 可用 `--mcp-profile-dir` 指向其他 profile 目录。

MCP 与 AGENTS.md/skill 可以同时启用；不启用 MCP 时 CLI 注入依然完整可用。
