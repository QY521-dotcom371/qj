# QJ 打包与桌面启动

QJ 目前提供两种分发形态：

1. **Python wheel**：适合已有 Python 3.12 / `uv` 的用户，安装后可获得 `qj` 命令。
2. **Windows 可执行文件**：PyInstaller 打包，适合不装 Python 的机器；启动后用 Edge/Chrome 的 `--app` 窗口运行青简。

桌面窗口不是 Tauri 壳，而是 `qj desktop`：启动本地 FastAPI 服务后，优先寻找 Edge/Chrome 并使用 `--app=http://127.0.0.1:8765/` 的独立窗口模式；找不到浏览器时回退到系统默认浏览器。当前本机没有 Rust/npm 工具链，因此没有在这里生成 Tauri 安装包。

## 构建 wheel

```powershell
uv build --wheel --out-dir dist
```

产物在 `dist/qj-0.4.1-py3-none-any.whl`。安装：

```powershell
uv tool install dist/qj-0.4.1-py3-none-any.whl
qj desktop -w D:\your-workspace
```

首次使用会把本地 embedding、重排和音视频模型下载到工作区的 `.qj/models/`，可先联网启动一次；也可以先用 `qj models pull -w <WORKSPACE>` 把模型预取好，再把 `.qj/models/` 随工作区带到离线机器。

## 构建 Windows exe

需要 PyInstaller（构建工具，不加入运行时依赖）；`build-exe.ps1` 如果发现没装，会自动用 `uv pip install` 安装：

```powershell
uv pip install pyinstaller
```

然后运行：

```powershell
.\packaging\build-exe.cmd
# 或者单文件版本
.\packaging\build-exe.cmd -OneFile
```

`build-exe.cmd` 会通过 `-ExecutionPolicy Bypass` 调用 PowerShell 脚本，避免本机禁止执行未签名 `.ps1` 时直接失败。

文本精简版：

```powershell
.\packaging\build-exe.cmd -OneFile -Lite
```

`qj-lite.exe` 保留文档/PDF/DOCX/网页摄入、检索、问答、会话、MCP 和模型预取；不包含 OCR、Whisper、PyAV、OpenCV、ffmpeg，不能处理音视频。需要音视频时使用完整版 `qj.exe`。两种 exe 名称不同，可同时存在于 `dist/`。精简版执行 `qj models pull` 时请加 `--no-whisper`。

产物：

- onedir：`dist\qj\qj.exe`（本机实测目录约 571 MB）
- onefile：`dist\qj.exe`（本机实测约 229 MB）
- 文本精简版 onefile：`dist\qj-lite.exe`（本机实测约 77 MB）

启动桌面模式：

```powershell
.\dist\qj\qj.exe desktop -w D:\your-workspace
# 单文件：
.\dist\qj.exe desktop -w D:\your-workspace
```

也可以直接用 `qj.exe` 的命令行；`desktop` 仍支持 `--no-browser` 做服务端验证。

## 安装与卸载

```powershell
# 默认安装到 %LOCALAPPDATA%\Programs\QingJian，并创建桌面/开始菜单快捷方式
.\packaging\install.cmd -Workspace D:\your-workspace

# 只安装到自定义目录、不创建快捷方式
.\packaging\install.cmd -Workspace D:\your-workspace -InstallDir D:\apps\QingJian -NoShortcuts

# 卸载（不会删除工作区的 .qj 资料）
.\packaging\install.ps1 -Uninstall -InstallDir D:\apps\QingJian
```

安装脚本会写入 `install.json` 记录版本和工作区；从 workspace 安装目录运行 `qj.exe doctor -w <WORKSPACE>` 可检查索引、模型、API Key 与 MCP 状态。`scripts\verify.ps1 -Workspace <WORKSPACE> -WithUI` 提供本地验证入口。

也可以照常使用命令行，例如：

```powershell
.\dist\qj.exe version
.\dist\qj.exe status -w D:\your-workspace
```

## 注意

- 当前 PyInstaller 构建会带上 PyAV、faster-whisper、RapidOCR、FastEmbed/ONNX Runtime 等依赖，产物较大；PyInstaller 只是把构建环境里的依赖冻结进目录/单文件。
- 完整版保留了 PyAV、faster-whisper、RapidOCR、OpenCV、ffmpeg 等音视频依赖；文本精简版 `qj-lite.exe` 排除了这些模块，体积约 77 MB。
- 单文件 exe 第一次启动需要解压到临时目录，启动时间会比 onedir 长；如果运行环境不允许写 `%TEMP%`，改用 onedir 或给该目录写权限。
- exe 未做代码签名；Windows SmartScreen 可能提示。正式分发还需要代码签名和安装器打包（当前 install.ps1 是用户级脚本安装器）。
- 用户数据（`.qj/qj.db`、模型缓存、上传文件）始终留在各自的工作区目录，不写进安装目录。
- 离线使用前可在有网环境执行 `qj models pull -w <WORKSPACE>`（`qj models status` 查看缓存），再把 `.qj/models/` 随工作区复制过去。
