param(
  [switch]$OneFile,
  [switch]$SkipWheel,
  [switch]$Lite
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONUTF8 = "1"

if (-not $SkipWheel) {
  $env:UV_CACHE_DIR = Join-Path $root ".uv-cache"
  uv build --wheel --out-dir (Join-Path $root "dist")
}

$py = Join-Path $root ".venv\Scripts\python.exe"
& $py -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
  $env:UV_CACHE_DIR = Join-Path $root ".uv-cache"
  uv pip install --python $py pyinstaller
}
& $py -m PyInstaller --version | Out-Host

$mode = if ($OneFile) { "--onefile" } else { "--onedir" }
$name = if ($Lite) { "qj-lite" } else { "qj" }
$collects = @(
  "qj", "fastembed", "tokenizers", "trafilatura", "mcp",
  "uvicorn", "fastapi", "starlette", "pydantic", "docx", "pypdf"
)
$excludes = @(
  "pytest", "_pytest", "py", "pluggy", "iniconfig",
  "onnxruntime.tools", "onnxruntime.transformers",
  "onnxruntime.quantization", "onnxruntime.datasets",
  "fastapi.testclient", "starlette.testclient"
)
if (-not $Lite) {
  $collects += @(
    "faster_whisper", "ctranslate2", "av",
    "rapidocr_onnxruntime", "imageio_ffmpeg", "opencc"
  )
} else {
  $excludes += @(
    "cv2", "shapely", "faster_whisper", "ctranslate2", "av",
    "rapidocr_onnxruntime", "imageio_ffmpeg", "opencc"
  )
}

$args = @(
  "--noconfirm", "--clean", $mode,
  "--name", $name,
  "--specpath", (Join-Path $root "packaging"),
  "--paths", (Join-Path $root "src"),
  "--icon", (Join-Path $root "packaging\qj.ico"),
  "--add-data", ((Join-Path $root "src\qj\ui") + ";qj\ui"),
  (Join-Path $root "packaging\qj_entry.py")
)
foreach ($package in $collects) {
  $args += @("--collect-all", $package)
}
foreach ($module in $excludes) {
  $args += @("--exclude-module", $module)
}
& $py -m PyInstaller @args
if ($LASTEXITCODE -eq 0) {
  New-Item -ItemType Directory -Force -Path (Join-Path $root "dist") | Out-Null
  Copy-Item -LiteralPath (Join-Path $root "packaging\qj.ico") -Destination (Join-Path $root "dist\qj.ico") -Force
}
