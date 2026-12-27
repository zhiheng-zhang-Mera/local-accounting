[CmdletBinding()]
param(
    [string]$OutputPath = ''
)

$ErrorActionPreference = 'Stop'
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
} catch { }

$installerDir = $PSScriptRoot
$repo = Split-Path -Parent $installerDir
if ([string]::IsNullOrWhiteSpace($OutputPath)) {
    $OutputPath = Join-Path (Join-Path (Join-Path $repo 'backend-go') 'bin') 'hengzhang.exe'
}
$OutputPath = [System.IO.Path]::GetFullPath($OutputPath)

$goCommand = Get-Command go.exe -ErrorAction SilentlyContinue
$goExe = if ($goCommand) { $goCommand.Source } else { $null }
if (-not $goExe) {
    $candidate = Join-Path (Join-Path (Join-Path $env:LOCALAPPDATA 'Programs') 'Go') 'bin\go.exe'
    if (Test-Path -LiteralPath $candidate) { $goExe = $candidate }
}
if (-not $goExe) {
    throw '未找到 Go 工具链。请先安装 Go 1.23 或更高版本，并确保 go.exe 在 PATH 中。'
}

$launcherDir = Join-Path (Join-Path $repo 'backend-go') 'launcher'
if (-not (Test-Path -LiteralPath (Join-Path $launcherDir 'main.go'))) {
    throw '缺少 Go 启动器源码 backend-go/launcher/main.go。'
}
$outDir = Split-Path -Parent $OutputPath
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

Push-Location (Join-Path $repo 'backend-go')
try {
    & $goExe build -trimpath -ldflags '-s -w' -o $OutputPath '.\launcher'
    if ($LASTEXITCODE -ne 0) { throw 'Go 启动器编译失败。' }
} finally {
    Pop-Location
}
if (-not (Test-Path -LiteralPath $OutputPath)) {
    throw 'Go 启动器输出文件不存在。'
}
Write-Host "Go 启动器已编译：$OutputPath（$([Math]::Round((Get-Item -LiteralPath $OutputPath).Length / 1MB, 2)) MB）"
