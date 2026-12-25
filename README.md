<p align="center">
  <img src="https://cdn.jsdelivr.net/gh/QY521-dotcom371/QingJian@main/docs/assets/icon.png" width="112" alt="青简图标">
</p>

<h1 align="center">青简 QJ</h1>

<p align="center"><strong>把散页，收成一卷。</strong></p>

<p align="center">
  一个本地优先的知识库：把文档、网页、课程录像和会议录音，<br>
  变成查得到、答得准、说得出出处的知识。
</p>

<p align="center"><strong>本地文档、网页、音视频知识库 · 带引用问答 · 支持 MCP 接入 AI Agent</strong></p>

<p align="center">
  <a href="https://github.com/QY521-dotcom371/QingJian/releases/latest">下载 Windows 用户版</a>
  ·
  <a href="docs/USER_GUIDE.md">使用手册</a>
  ·
  <a href="docs/SPEC.md">技术规格</a>
  ·
  <a href="https://gitee.com/hall-stake/QingJian">Gitee 镜像</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-0.4.1-b3472d" alt="version">
  <img src="https://img.shields.io/badge/python-3.12+-3776AB?logo=python&logoColor=white" alt="python">
  <img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="license">
  <img src="https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-0078D4?logo=windows&logoColor=white" alt="platform">
</p>

---

## 为什么会有青简

你大概也遇到过这些时刻：

- 一份资料已经翻了三遍，还是找不到印象里的那句话；
- 一段四十分钟的课程录像，只记得里面出现过某个词；
- AI 回答得很快、很顺，但你不敢确定它是不是在猜；
- 想让自己常用的 AI 助手读懂资料，却不想把整个文档库上传到云端。

青简想解决的就是这件事。

它不要求你先把笔记整理得很漂亮，也不要求把所有资料交给某个云服务。它更像一张放在本机的书桌：资料放进来，索引慢慢建起来，之后你可以直接问它，也可以让 AI 助手来查。

每条回答都应该有证据。答案里的 `[qj:id]` 会指向某一份资料、某一页、某一个片段；如果是视频或音频，还会指向具体时间。找不到依据时，青简会直接说找不到，而不是把猜测说成事实。

## 它能做什么

### 把资料收进来

支持 Markdown、TXT、PDF、DOCX、网页，以及常见音频和视频。

| 类型 | 格式 |
| --- | --- |
| 文档 | `md`、`txt`、`pdf`、`docx`、单个 URL |
| 视频 | `mp4`、`mov`、`mkv`、`webm`、`avi`、`m4v` |
| 音频 | `mp3`、`wav`、`m4a`、`flac`、`ogg`、`aac` |

### 听懂、看懂音视频

- 本地语音转写：faster-whisper，默认 `small` 模型；
- 视频关键帧 OCR：RapidOCR，默认每 5 秒抽一帧；
- 片头、片尾画面识别；
- 重复字幕、水印文字去重；
- 每个片段保留开始时间与结束时间，点击引用可以跳回对应位置。

### 找到证据，再回答问题

- SQLite FTS5 中文检索 + 本地向量检索，混合排序；
- 可选的本地 reranker 重排；
- 默认使用本地 embedding 模型，不依赖 API Key；
- 回答模型支持任意 OpenAI 兼容的 `/chat/completions` 接口；
- 回答中的引用编号会校验，必须来自本轮检索到的证据；
- 没有足够依据时拒答，不编造。

### 围绕一个话题继续问

会话有持久化记录，可以新建、切换、搜索、重命名和删除；可以给一个会话限定资料范围，也可以多轮追问。

历史只用来理解上下文，最终引用仍然只认本轮检索到的证据。

### 资料会跟着变化更新

`qj sync` 检查文件变化，`qj watch` 持续看护目录；界面里也有「检查更新」。内容没变不会重建，改过的文件会重新切片入库，删除的源文件会从索引里移除。

### 给 AI Agent 一套本地证据

`qj serve` 是一个标准 MCP stdio server，提供四个工具：

- `qj_search`
- `qj_fetch`
- `qj_status`
- `qj_list_docs`

无论你用的是 DSH、Cursor、Claude Desktop，还是别的支持 MCP 的客户端，都可以把它当作本地知识来源。DSH 目前是适配最完整的第一个宿主，但不是唯一选择。

## 适合谁用

- 教师、培训师、课程制作团队：把课程录像、讲义和 PDF 整理成可提问的课程库；
- 研究生、研究人员、咨询顾问：在论文、教材、报告里找依据和页码；
- 内容创作者：从长视频、访谈、直播回放中找某句话、某段画面；
- 小型技术团队：把 README、设计文档、事故复盘和会议记录交给 AI 助手检索；
- 重视资料隐私的个人用户：索引留在本机；需要完全离线时，搭配本地模型使用。

## 看一眼

| 找答案 | 添资料 |
| --- | --- |
| ![找答案](https://cdn.jsdelivr.net/gh/QY521-dotcom371/QingJian@main/docs/assets/home.png) | ![添资料](https://cdn.jsdelivr.net/gh/QY521-dotcom371/QingJian@main/docs/assets/add.png) |

![多轮对话](https://cdn.jsdelivr.net/gh/QY521-dotcom371/QingJian@main/docs/assets/session.png)

## 下载 Windows 用户版

[**前往 Releases 下载**](https://github.com/QY521-dotcom371/QingJian/releases/latest)

用户包已经包含：

- 完整版 onedir 应用，不需要安装 Python；
- `启动青简.cmd`：一键启动并自动建立默认工作区；
- `创建桌面快捷方式.cmd`：生成「青简」桌面图标；
- `设置API密钥.cmd`：保存可选的大模型 API Key；
- 可直接用浏览器打开的产品介绍与使用手册。

### 第一次使用

1. 完整解压压缩包；
2. 双击 `启动青简.cmd`；
3. 等待浏览器中的青简界面打开；
4. 进入「添资料」导入自己的文件；
5. 在「找答案」里输入问题。

详细步骤见 [使用手册](docs/USER_GUIDE.md)。

> 启动后的黑色窗口是本地服务，请不要关闭；可以最小化。  
> 不需要直接双击 `app\qj.exe`，它是命令行程序。

## 配置 AI 问答

不配置模型也可以正常检索、查看片段和出处。

想使用 AI 回答时，在界面「布置与接入 → 问答模型」里填写：

- **接口地址**：任意 OpenAI 兼容的 `/chat/completions` 地址；
- **模型名**：例如本地 Ollama 的 `qwen2.5:7b`；
- **认证方式**：一般选 `Bearer`；
- **API Key**：通过环境变量 `QJ_LLM_API_KEY` 提供，或直接用 Windows 用户包里的 `设置API密钥.cmd`。

本地 Ollama 示例：

```text
地址：http://127.0.0.1:11434/v1
模型：qwen2.5:7b
Key：不需要
```

使用云端模型时，你的问题和检索到的资料片段会发送给对应的模型服务商；使用本地模型时不会离开本机。

## 从源码运行

需要 Python 3.12+、[uv](https://docs.astral.sh/uv/) 和 Node.js（只用于检查前端语法）。

```powershell
git clone https://github.com/QY521-dotcom371/QingJian.git
cd qj

uv venv --python 3.12
uv pip install -e ".[dev]"

uv run qj init -w ..\my-workspace
uv run qj add -w ..\my-workspace .\docs
uv run qj ui -w ..\my-workspace
```

Windows 上也可以用桌面窗口模式：

```powershell
uv run qj desktop -w ..\my-workspace
```

常用检查：

```powershell
uv run pytest -q
node --check src\qj\ui\app.js
```

更多命令和配置说明见 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) 和 [docs/SPEC.md](docs/SPEC.md)。

## 质量与评测

仓库里有三层检查：

- **36 个自动化测试**：切块、检索、问答、会话、MCP、UI、模型缓存等；
- **检索评测**：`qj eval`，关注命中、引用就绪、拒答和时间戳；
- **答案级评测**：`qj eval-answers` 与 `qj verify-answers`，关注回答正确率、引用合法率、引用忠实度和延迟。

评测题目和报告位于 [`eval/`](eval/)。它们不能代替真实用户验证，但可以用来防止“越改越差”。

## 当前状态与下一步

当前版本是 **0.4.1**：核心流程已经可以日常使用，但还在打磨发布体验。

接下来会继续做：

- Windows 代码签名和更正式的安装向导；
- 首次启动向导：选择工作区、配置模型、导入示例资料；
- 会话合并去重与更细的字幕区域裁剪；
- `hf-mirror` 自动回退；
- 更轻量的原生桌面壳；
- 多人共享、权限与审计——这部分目前还没有，所以青简现在更定位为**个人或小团队的单机知识库**。

## 参与和反馈

如果你在使用中遇到问题，或者发现某类资料检索效果不好，欢迎提 Issue，最好带上：

- 资料类型和大致规模；
- 你问的问题；
- 实际结果和预期结果；
- 是否能稳定复现。

如果你愿意贡献代码，欢迎先开 Issue 说明想法，再提交 Pull Request。

## 许可证

青简 QJ 使用 [Apache-2.0](LICENSE) 许可证。第三方组件说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

---

<p align="center">
  <sub>把散页，收成一卷。</sub>
</p>
