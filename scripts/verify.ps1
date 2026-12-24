param(
  [string]$Workspace = "",
  [string]$Exe = "",
  [int]$Port = 8785,
  [switch]$WithEval,
  [switch]$WithUI
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$verifyTemp = Join-Path $root ".demo\verify-temp"
New-Item -ItemType Directory -Force -Path $verifyTemp | Out-Null
$env:TEMP = $verifyTemp
$env:TMP = $verifyTemp
$py = Join-Path $root ".venv\Scripts\python.exe"
$qj = Join-Path $root ".venv\Scripts\qj.exe"
if (-not (Test-Path $py)) {
  throw "缺少 .venv；先在 $root 运行 uv sync --extra dev"
}

function Invoke-Step {
  param([string]$Name, [scriptblock]$Body)
  Write-Host "== $Name =="
  & $Body
  if ($LASTEXITCODE -ne 0) {
    throw "$Name failed (exit $LASTEXITCODE)"
  }
}

Invoke-Step "pytest" { & $py -m pytest -q -p no:cacheprovider }
Invoke-Step "frontend syntax" { node --check (Join-Path $root "src\qj\ui\app.js") }
Invoke-Step "qj version" { & $qj version }

if ($Workspace) {
  Invoke-Step "model cache" { & $qj models status -w $Workspace --json }
  Invoke-Step "doctor" { & $qj doctor -w $Workspace --json }
  if ($WithEval) {
    Invoke-Step "retrieval eval" {
      & $qj eval -w $Workspace (Join-Path $root "eval\questions.jsonl") --top 5 --json
    }
  }
}

if ($Exe) {
  $exePath = (Resolve-Path -LiteralPath $Exe).Path
  Invoke-Step "packaged exe version" { & $exePath version }
}

if ($WithUI) {
  if (-not $Workspace) { throw "-WithUI requires -Workspace" }
  $port = $Port
  $process = Start-Process -FilePath $qj -ArgumentList @("ui", "-w", $Workspace, "--port", $port, "--no-browser") -PassThru -WindowStyle Hidden
  try {
    $ready = $false
    for ($i = 0; $i -lt 40; $i++) {
      try {
        $response = Invoke-WebRequest -Uri "http://127.0.0.1:$port/api/status" -UseBasicParsing -TimeoutSec 2
        if ($response.StatusCode -eq 200) { $ready = $true; break }
      } catch {
        Start-Sleep -Milliseconds 500
      }
    }
    if (-not $ready) { throw "UI did not become ready" }
    $page = Invoke-WebRequest -Uri "http://127.0.0.1:$port/" -UseBasicParsing -TimeoutSec 5
    if ($page.StatusCode -ne 200) { throw "UI page failed" }
    Write-Host "UI OK: http://127.0.0.1:$port/"
  } finally {
    Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
  }
}

Write-Host "all checks passed"
