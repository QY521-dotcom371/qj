param(
  [string]$Workspace = "",
  [string]$InstallDir = "",
  [Alias("Source")]
  [string]$QjExe = "",
  [switch]$NoShortcuts,
  [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
if (-not $InstallDir) {
  $InstallDir = Join-Path $env:LOCALAPPDATA "Programs\QingJian"
}

function New-QjShortcut {
  param([string]$ShortcutPath, [string]$Exe, [string]$Arguments, [string]$WorkingDirectory)
  $shell = New-Object -ComObject WScript.Shell
  $shortcut = $shell.CreateShortcut($ShortcutPath)
  $shortcut.TargetPath = $Exe
  $shortcut.Arguments = $Arguments
  $shortcut.WorkingDirectory = $WorkingDirectory
  $shortcut.IconLocation = "$Exe,0"
  $shortcut.Description = "青简 QJ"
  $shortcut.Save()
}

$desktopShortcut = Join-Path ([Environment]::GetFolderPath("Desktop")) "青简.lnk"
$startMenuShortcut = Join-Path ([Environment]::GetFolderPath("Programs")) "青简.lnk"
$manifestPath = Join-Path $InstallDir "install.json"

if ($Uninstall) {
  if (-not $NoShortcuts) {
    Remove-Item -LiteralPath $desktopShortcut -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $startMenuShortcut -Force -ErrorAction SilentlyContinue
  }
  Remove-Item -LiteralPath (Join-Path $InstallDir "qj.exe") -Force -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath $manifestPath -Force -ErrorAction SilentlyContinue
  if ((Test-Path $InstallDir) -and -not (Get-ChildItem $InstallDir -Force -ErrorAction SilentlyContinue)) {
    Remove-Item -LiteralPath $InstallDir -Force -ErrorAction SilentlyContinue
  }
  Write-Host "已卸载青简程序；工作区资料和 .qj 未被删除。"
  exit 0
}

if (-not $QjExe) {
  $candidates = @(
    (Join-Path $root "dist\qj.exe"),
    (Join-Path $root "dist\qj\qj.exe")
  )
  foreach ($candidate in $candidates) {
    if (Test-Path -LiteralPath $candidate) {
      $QjExe = $candidate
      break
    }
  }
}
if (-not $QjExe -or -not (Test-Path -LiteralPath $QjExe)) {
  throw "找不到 qj.exe；先运行 packaging\build-exe.cmd -OneFile"
}
if (-not $Workspace) {
  $answer = Read-Host "青简工作区目录（直接回车使用当前目录 $((Get-Location).Path)）"
  if ($answer) { $Workspace = $answer } else { $Workspace = (Get-Location).Path }
}
$Workspace = [System.IO.Path]::GetFullPath($Workspace)
if (-not (Test-Path -LiteralPath $Workspace)) {
  New-Item -ItemType Directory -Path $Workspace -Force | Out-Null
}

New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
$installedExe = Join-Path $InstallDir "qj.exe"
if ([System.IO.Path]::GetFullPath($QjExe) -ne [System.IO.Path]::GetFullPath($installedExe)) {
  Copy-Item -LiteralPath $QjExe -Destination $installedExe -Force
}

$version = "unknown"
try {
  $versionOutput = & $installedExe version 2>$null
  if ($LASTEXITCODE -eq 0) {
    $version = ($versionOutput | Out-String).Trim()
  }
} catch {
  $version = "unknown"
}
$manifest = [ordered]@{
  name = "QingJian"
  version = $version
  exe = $installedExe
  workspace = $Workspace
  installed_at = (Get-Date).ToString("o")
}
$manifest | ConvertTo-Json | Set-Content -LiteralPath $manifestPath -Encoding UTF8

if (-not $NoShortcuts) {
  $shortcutArgs = 'desktop -w "' + $Workspace + '"'
  New-QjShortcut -ShortcutPath $desktopShortcut -Exe $installedExe -Arguments $shortcutArgs -WorkingDirectory $Workspace
  New-QjShortcut -ShortcutPath $startMenuShortcut -Exe $installedExe -Arguments $shortcutArgs -WorkingDirectory $Workspace
}

Write-Host "已安装: $installedExe ($version)"
Write-Host "工作区: $Workspace"
if (-not (Test-Path (Join-Path $Workspace ".qj"))) {
  Write-Host ('提示: 该工作区尚未初始化；先运行 "' + $installedExe + ' init -w "' + $Workspace + '"，再启动桌面快捷方式。')
}
if (-not $NoShortcuts) {
  Write-Host "快捷方式: $desktopShortcut；$startMenuShortcut"
}
Write-Host ('卸载: powershell -ExecutionPolicy Bypass -File "' + $PSCommandPath + '" -Uninstall -InstallDir "' + $InstallDir + '"')
