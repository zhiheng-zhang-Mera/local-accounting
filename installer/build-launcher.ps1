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
    throw '未找到 Go 工具链。请安装 Go 1.26 或更高版本，并确保 go.exe 在 PATH 中。'
}

$serverDir = Join-Path (Join-Path $repo 'backend-go') 'server'
if (-not (Test-Path -LiteralPath (Join-Path $serverDir 'main.go'))) {
    throw '缺少纯 Go 服务源码 backend-go/server/main.go。'
}
$frontendDist = Join-Path (Join-Path $repo 'frontend') 'dist'
if (-not (Test-Path -LiteralPath (Join-Path $frontendDist 'index.html'))) {
    throw '缺少 frontend/dist/index.html；请先执行 npm run build。'
}

# Single-exe purity: embed the authoritative schema, seeds and built frontend.
$embedded = Join-Path $serverDir 'embedded'
$embeddedContracts = Join-Path $embedded 'contracts'
$embeddedSeeds = Join-Path $embedded 'seeds'
$embeddedFrontend = Join-Path (Join-Path $embedded 'frontend') 'dist'
foreach ($dir in @($embeddedContracts, $embeddedSeeds, (Split-Path -Parent $embeddedFrontend))) {
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
}
Copy-Item -LiteralPath (Join-Path (Join-Path $repo 'contracts') 'schema.sql') -Destination (Join-Path $embeddedContracts 'schema.sql') -Force
Copy-Item -Path (Join-Path (Join-Path $repo 'seeds') '*') -Destination $embeddedSeeds -Force
if (Test-Path -LiteralPath $embeddedFrontend) {
    Remove-Item -LiteralPath $embeddedFrontend -Recurse -Force
}
Copy-Item -LiteralPath $frontendDist -Destination $embeddedFrontend -Recurse -Force
# Keep the embedded copy deterministic across Windows CRLF / Unix LF builds.
$embeddedHtml = Join-Path $embeddedFrontend 'index.html'
if (Test-Path -LiteralPath $embeddedHtml) {
    $htmlText = [System.IO.File]::ReadAllText($embeddedHtml).Replace("`r`n", "`n").Replace("`r", "`n")
    [System.IO.File]::WriteAllText($embeddedHtml, $htmlText, (New-Object System.Text.UTF8Encoding($false)))
}

$outDir = Split-Path -Parent $OutputPath
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
$oldGoProxy = $env:GOPROXY
try {
    Push-Location (Join-Path $repo 'backend-go')
    try {
        & $goExe build -trimpath -ldflags '-s -w' -o $OutputPath '.\server'
        if ($LASTEXITCODE -ne 0) { throw '纯 Go 单文件程序编译失败。' }
    } finally {
        Pop-Location
    }
} finally {
    $env:GOPROXY = $oldGoProxy
}
if (-not (Test-Path -LiteralPath $OutputPath)) {
    throw 'Go 单文件程序输出文件不存在。'
}
Write-Host "纯 Go 单文件程序已编译：$OutputPath（$([Math]::Round((Get-Item -LiteralPath $OutputPath).Length / 1MB, 2)) MB）"
