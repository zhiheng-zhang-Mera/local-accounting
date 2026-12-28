[CmdletBinding()]
param(
    [string]$OutputZip = '',
    [string]$CacheDir = '',
    [string]$PythonExe = '',
    [switch]$SkipFrontendBuild,
    [switch]$SkipGoBuild,
    [switch]$ReuseRuntimes
)

$ErrorActionPreference = 'Stop'
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
} catch { }

function Resolve-BuildArchitecture {
    $value = "$env:PROCESSOR_ARCHITEW6432 $env:PROCESSOR_ARCHITECTURE"
    if ($value -match 'ARM64') { return 'win_arm64' }
    return 'win_amd64'
}

$installerDir = $PSScriptRoot
$repo = Split-Path -Parent $installerDir
$config = Get-Content -LiteralPath (Join-Path $installerDir 'runtime-config.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$version = [string]$config.package_version
if ([string]::IsNullOrWhiteSpace($OutputZip)) {
    $OutputZip = Join-Path $repo ("衡账-快速安装包-v$version.zip")
}
$OutputZip = [System.IO.Path]::GetFullPath($OutputZip)
$hostArchitecture = Resolve-BuildArchitecture

if (-not $SkipFrontendBuild) {
    Write-Host '正在构建前端静态产物……'
    Push-Location (Join-Path $repo 'frontend')
    try {
        & npm run build
        if ($LASTEXITCODE -ne 0) { throw '前端构建失败，无法生成安装包。' }
    } finally {
        Pop-Location
    }
}
if (-not (Test-Path -LiteralPath (Join-Path (Join-Path (Join-Path $repo 'frontend') 'dist') 'index.html'))) {
    throw '缺少 frontend/dist/index.html，请先运行前端构建。'
}

$launcherPath = Join-Path (Join-Path (Join-Path $repo 'backend-go') 'bin') 'hengzhang.exe'
if (-not $SkipGoBuild) {
    Write-Host '正在编译纯 Go 单文件程序（内嵌前端、schema 与 seeds）……'
    & (Join-Path $installerDir 'build-launcher.ps1') -OutputPath $launcherPath
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $launcherPath)) {
        throw '纯 Go 单文件程序编译失败，无法生成安装包。'
    }
} elseif (-not (Test-Path -LiteralPath $launcherPath)) {
    throw '指定了 -SkipGoBuild，但不存在已编译的 hengzhang.exe。'
}

Write-Host '正在整理纯净版安装包目录……'
$stageRoot = Join-Path (Join-Path $repo '.tmp') 'package-stage'
if (Test-Path -LiteralPath $stageRoot) {
    Remove-Item -LiteralPath $stageRoot -Recurse -Force
}
$stageDir = Join-Path $stageRoot '衡账-快速安装包'
New-Item -ItemType Directory -Force -Path $stageDir | Out-Null

Copy-Item -LiteralPath $launcherPath -Destination (Join-Path $stageDir 'hengzhang.exe') -Force
foreach ($launcher in Get-ChildItem -LiteralPath (Join-Path $installerDir 'launchers') -File) {
    Copy-Item -LiteralPath $launcher.FullName -Destination $stageDir -Force
}
$installerTarget = Join-Path $stageDir 'installer'
New-Item -ItemType Directory -Force -Path $installerTarget | Out-Null
foreach ($name in @('install.ps1', 'runtime-config.json')) {
    Copy-Item -LiteralPath (Join-Path $installerDir $name) -Destination $installerTarget -Force
}
$assetsTarget = Join-Path $installerTarget 'assets'
New-Item -ItemType Directory -Force -Path $assetsTarget | Out-Null
Copy-Item -LiteralPath (Join-Path (Join-Path $installerDir 'assets') '使用说明.txt') -Destination $assetsTarget -Force
Copy-Item -LiteralPath (Join-Path (Join-Path $installerDir 'assets') '使用说明.txt') -Destination $stageDir -Force
foreach ($name in @('README.md', '使用说明书.md')) {
    Copy-Item -LiteralPath (Join-Path $repo $name) -Destination $stageDir -Force
}

$files = @(Get-ChildItem -LiteralPath $stageDir -Recurse -File)
$totalBytes = [int64](($files | Measure-Object -Property Length -Sum).Sum)
$manifest = [ordered]@{
    name = [string]$config.package_name
    version = $version
    distribution = 'pure-go-single-exe'
    api_version = '1.1.0'
    schema_version = '3'
    launcher_version = [string]$config.launcher_version
    launcher = 'hengzhang.exe'
    architecture = $hostArchitecture
    embedded = @('frontend/dist', 'contracts/schema.sql', 'seeds/small_biz_accounts.json', 'seeds/cash_flow_items.json', 'seeds/report_formulas.json')
    python_runtime_required = $false
    node_runtime_required = $false
    go_runtime_required = $false
    file_count = $files.Count + 1
    uncompressed_bytes = $totalBytes
    built_at = (Get-Date).ToString('o')
    features = @('多账套复式记账', '凭证审核过账红冲', '三大财务报表与 Excel/CSV 导出', '客户公司经营台账', '商品库存台账、全账套应收应付汇总、交易查询与编辑', '出纳流水导入并生成草稿', '科目/凭证 Excel 批量导入导出', '备份恢复与自检', '关闭最后一个页面自动落盘退出', '纯 Go 单文件程序')
}
$manifestPath = Join-Path $stageDir 'package-manifest.json'
[System.IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))
$files = @(Get-ChildItem -LiteralPath $stageDir -Recurse -File)

$outputDir = Split-Path -Parent $OutputZip
New-Item -ItemType Directory -Force -Path $outputDir | Out-Null
if (Test-Path -LiteralPath $OutputZip) {
    Remove-Item -LiteralPath $OutputZip -Force
}
Write-Host '正在压缩纯净版快速安装包……'
Compress-Archive -Path $stageDir -DestinationPath $OutputZip -CompressionLevel Optimal -Force
$hash = (Get-FileHash -LiteralPath $OutputZip -Algorithm SHA256).Hash
$checksumPath = "$OutputZip.sha256"
[System.IO.File]::WriteAllText($checksumPath, "$hash  $(Split-Path -Leaf $OutputZip)`r`n", (New-Object System.Text.UTF8Encoding($false)))
$zipSizeMb = [Math]::Round((Get-Item -LiteralPath $OutputZip).Length / 1MB, 2)
$rawSizeMb = [Math]::Round($totalBytes / 1MB, 2)
Write-Host ''
Write-Host '纯净版快速安装包构建完成。' -ForegroundColor Green
Write-Host "安装包：$OutputZip"
Write-Host "压缩包大小：$zipSizeMb MB；解压后约：$rawSizeMb MB；文件数：$($files.Count)"
Write-Host "SHA-256：$hash"
Write-Host "校验文件：$checksumPath"
