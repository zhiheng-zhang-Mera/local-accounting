[CmdletBinding()]
param(
    [string]$OutputZip = '',
    [string]$CacheDir = '',
    [string]$PythonExe = '',
    [switch]$SkipFrontendBuild,
    [switch]$ReuseRuntimes
)

$ErrorActionPreference = 'Stop'
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
} catch { }
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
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
if ([string]::IsNullOrWhiteSpace($CacheDir)) {
    $CacheDir = Join-Path (Join-Path $repo '.tmp') 'installer-cache'
}
$CacheDir = [System.IO.Path]::GetFullPath($CacheDir)
if ([string]::IsNullOrWhiteSpace($PythonExe)) {
    $venvPython = Join-Path (Join-Path (Join-Path $repo '.venv') 'Scripts') 'python.exe'
    if (Test-Path -LiteralPath $venvPython) {
        $PythonExe = $venvPython
    } else {
        $PythonExe = 'python'
    }
}
$buildPython = $PythonExe

New-Item -ItemType Directory -Force -Path $CacheDir | Out-Null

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
$distDir = Join-Path (Join-Path $repo 'frontend') 'dist'
if (-not (Test-Path -LiteralPath (Join-Path $distDir 'index.html'))) {
    throw '缺少 frontend/dist/index.html，请先运行前端构建。'
}

$requirementsPath = Join-Path $installerDir 'requirements-runtime.txt'
$runtimeCache = Join-Path $CacheDir 'runtime'
$hostArchitecture = Resolve-BuildArchitecture

Write-Host '正在编译 Go 原生启动器……'
$launcherPath = Join-Path (Join-Path (Join-Path $repo 'backend-go') 'bin') 'hengzhang.exe'
& (Join-Path $installerDir 'build-launcher.ps1') -OutputPath $launcherPath
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $launcherPath)) {
    throw 'Go 原生启动器编译失败，无法生成安装包。'
}

foreach ($architecture in $config.architectures) {
    $slug = if ($architecture -eq 'win_amd64') { 'amd64' } else { 'arm64' }
    $runtimeArchDir = Join-Path $runtimeCache $architecture
    $pythonDir = Join-Path $runtimeArchDir 'python'
    $runtimePythonExe = Join-Path $pythonDir 'python.exe'
    $siteDir = Join-Path (Join-Path $pythonDir 'Lib') 'site-packages'
    $expectedCore = Join-Path (Join-Path $siteDir 'pydantic_core') ("_pydantic_core.cp$($config.python_series)-$architecture.pyd")
    $needsBuild = (-not $ReuseRuntimes) -or (-not (Test-Path -LiteralPath $runtimePythonExe)) -or (-not (Test-Path -LiteralPath $expectedCore))
    if ($needsBuild) {
        Write-Host "正在准备 $architecture 的内置运行时（Python $($config.python_version)）……"
        if (Test-Path -LiteralPath $runtimeArchDir) {
            Remove-Item -LiteralPath $runtimeArchDir -Recurse -Force
        }
        New-Item -ItemType Directory -Force -Path $pythonDir | Out-Null
        $embedZip = Join-Path $CacheDir ("python-$($config.python_version)-embed-$slug.zip")
        if (-not (Test-Path -LiteralPath $embedZip)) {
            $embedUrl = "https://www.python.org/ftp/python/$($config.python_version)/python-$($config.python_version)-embed-$slug.zip"
            Write-Host "下载官方嵌入式运行时：$embedUrl"
            Invoke-WebRequest -Uri $embedUrl -OutFile $embedZip -TimeoutSec 300
        }
        Expand-Archive -LiteralPath $embedZip -DestinationPath $pythonDir -Force
        New-Item -ItemType Directory -Force -Path $siteDir | Out-Null

        $pthName = "python$($config.python_series)._pth"
        $pthLines = @(
            "python$($config.python_series).zip",
            '.',
            'Lib\site-packages',
            '..\..\..\backend-py',
            'import site'
        )
        [System.IO.File]::WriteAllLines(
            (Join-Path $pythonDir $pthName),
            $pthLines,
            (New-Object System.Text.UTF8Encoding($false))
        )

        & $buildPython -m pip install --disable-pip-version-check --no-compile --only-binary=:all: `
            --target $siteDir --platform $architecture `
            --python-version $config.python_abi_version --implementation cp `
            --abi "cp$($config.python_series)" -r $requirementsPath
        if ($LASTEXITCODE -ne 0) {
            throw "$architecture 运行时依赖安装失败。"
        }
        if (-not (Test-Path -LiteralPath $expectedCore)) {
            throw "$architecture 运行时缺少匹配的 pydantic-core 原生模块：$expectedCore"
        }
    } else {
        Write-Host "复用已缓存的 $architecture 运行时。"
    }

    if ($architecture -eq $hostArchitecture) {
        & $runtimePythonExe -c "import fastapi, pydantic_core, openpyxl"
        if ($LASTEXITCODE -ne 0) {
            throw "$architecture 内置运行时导入自检失败。"
        }
    }
}

Write-Host '正在整理安装包目录……'
$stageRoot = Join-Path (Join-Path $repo '.tmp') 'package-stage'
if (Test-Path -LiteralPath $stageRoot) {
    Remove-Item -LiteralPath $stageRoot -Recurse -Force
}
$stageDir = Join-Path $stageRoot '衡账-快速安装包'
New-Item -ItemType Directory -Force -Path $stageDir | Out-Null

$backendTarget = Join-Path $stageDir 'backend-py'
New-Item -ItemType Directory -Force -Path $backendTarget | Out-Null
Copy-Item -LiteralPath (Join-Path (Join-Path $repo 'backend-py') 'app') -Destination $backendTarget -Recurse -Force
Copy-Item -LiteralPath (Join-Path (Join-Path $repo 'backend-py') 'pyproject.toml') -Destination $backendTarget -Force
Get-ChildItem -LiteralPath $backendTarget -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force

foreach ($name in @('contracts', 'seeds')) {
    Copy-Item -LiteralPath (Join-Path $repo $name) -Destination $stageDir -Recurse -Force
}
$frontendTarget = Join-Path (Join-Path $stageDir 'frontend') 'dist'
New-Item -ItemType Directory -Force -Path $frontendTarget | Out-Null
Copy-Item -Path (Join-Path $distDir '*') -Destination $frontendTarget -Recurse -Force

foreach ($name in @('AGENT_WORKBOOK.txt', 'README.md')) {
    Copy-Item -LiteralPath (Join-Path $repo $name) -Destination $stageDir -Force
}

$installerTarget = Join-Path $stageDir 'installer'
New-Item -ItemType Directory -Force -Path $installerTarget | Out-Null
foreach ($name in @('install.ps1', 'start.ps1', 'runtime-config.json', 'requirements-runtime.txt')) {
    Copy-Item -LiteralPath (Join-Path $installerDir $name) -Destination $installerTarget -Force
}
New-Item -ItemType Directory -Force -Path (Join-Path $installerTarget 'assets') | Out-Null
Copy-Item -LiteralPath (Join-Path (Join-Path $installerDir 'assets') '使用说明.txt') -Destination $installerTarget -Force
foreach ($launcher in Get-ChildItem -LiteralPath (Join-Path $installerDir 'launchers') -File) {
    Copy-Item -LiteralPath $launcher.FullName -Destination $stageDir -Force
}
Copy-Item -LiteralPath $launcherPath -Destination (Join-Path $stageDir 'hengzhang.exe') -Force
Copy-Item -LiteralPath (Join-Path (Join-Path $installerDir 'assets') '使用说明.txt') -Destination $stageDir -Force

$runtimeStage = Join-Path $stageDir 'runtime'
New-Item -ItemType Directory -Force -Path $runtimeStage | Out-Null
foreach ($architecture in $config.architectures) {
    $source = Join-Path $runtimeCache $architecture
    $target = Join-Path $runtimeStage $architecture
    Copy-Item -LiteralPath $source -Destination $target -Recurse -Force
    Get-ChildItem -LiteralPath $target -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force
}

$files = @(Get-ChildItem -LiteralPath $stageDir -Recurse -File)
$totalBytes = [int64](($files | Measure-Object -Property Length -Sum).Sum)
$manifest = [ordered]@{
    name = [string]$config.package_name
    version = $version
    api_version = '1.1.0'
    schema_version = '3'
    launcher_version = [string]$config.launcher_version
    launcher = 'hengzhang.exe'
    python_version = [string]$config.python_version
    architectures = @($config.architectures)
    file_count = $files.Count + 1
    uncompressed_bytes = $totalBytes
    built_at = (Get-Date).ToString('o')
    features = @('多账套复式记账', '凭证审核过账红冲', '三大财务报表与 Excel 导出', '客户公司经营台账', '出纳流水导入', 'CSV 批量导出', '备份恢复与自检', 'Go 原生启动器')
}
$manifestPath = Join-Path $stageDir 'package-manifest.json'
[System.IO.File]::WriteAllText(
    $manifestPath,
    ($manifest | ConvertTo-Json -Depth 5),
    (New-Object System.Text.UTF8Encoding($false))
)
$files = @(Get-ChildItem -LiteralPath $stageDir -Recurse -File)

$outputDir = Split-Path -Parent $OutputZip
New-Item -ItemType Directory -Force -Path $outputDir | Out-Null
if (Test-Path -LiteralPath $OutputZip) {
    Remove-Item -LiteralPath $OutputZip -Force
}
Write-Host '正在压缩快速安装包（x64 与 ARM64 运行时）……'
Compress-Archive -Path $stageDir -DestinationPath $OutputZip -CompressionLevel Optimal -Force
$hash = (Get-FileHash -LiteralPath $OutputZip -Algorithm SHA256).Hash
$checksumPath = "$OutputZip.sha256"
[System.IO.File]::WriteAllText(
    $checksumPath,
    "$hash  $(Split-Path -Leaf $OutputZip)`r`n",
    (New-Object System.Text.UTF8Encoding($false))
)
$zipSizeMb = [Math]::Round((Get-Item -LiteralPath $OutputZip).Length / 1MB, 1)
$rawSizeMb = [Math]::Round($totalBytes / 1MB, 1)
Write-Host ''
Write-Host '快速安装包构建完成。' -ForegroundColor Green
Write-Host "安装包：$OutputZip"
Write-Host "压缩包大小：$zipSizeMb MB；解压后约：$rawSizeMb MB；文件数：$($files.Count)"
Write-Host "SHA-256：$hash"
Write-Host "校验文件：$checksumPath"
