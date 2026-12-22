[CmdletBinding()]
param(
    [ValidateRange(0, 65535)]
    [int]$Port = 0,
    [switch]$NoBrowser,
    [switch]$LowMemory
)

$ErrorActionPreference = 'Stop'
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
    # Console encoding is not available in some redirected hosts; startup still works.
}

function Resolve-WindowsArchitecture {
    $candidates = @($env:PROCESSOR_ARCHITEW6432, $env:PROCESSOR_ARCHITECTURE)
    foreach ($candidate in $candidates) {
        if ([string]::IsNullOrWhiteSpace($candidate)) { continue }
        switch ($candidate.ToUpperInvariant()) {
            'AMD64' { return 'win_amd64' }
            'ARM64' { return 'win_arm64' }
        }
    }
    try {
        $osArch = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString()
        if ($osArch -eq 'X64') { return 'win_amd64' }
        if ($osArch -eq 'Arm64') { return 'win_arm64' }
    } catch { }
    throw '仅支持 64 位 Windows（AMD64/x64 或 ARM64），当前处理器架构不受支持。'
}

function Test-TcpPortAvailable {
    param([int]$Candidate)
    $listener = $null
    try {
        $listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $Candidate)
        $listener.Start()
        $listener.Stop()
        return $true
    } catch {
        if ($null -ne $listener) {
            try { $listener.Stop() } catch { }
        }
        return $false
    }
}

function Get-TotalMemoryMb {
    try {
        $computer = Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction Stop
        if ($computer.TotalPhysicalMemory -gt 0) {
            return [int][Math]::Round($computer.TotalPhysicalMemory / 1MB)
        }
    } catch { }
    return 0
}

$installerDir = $PSScriptRoot
$appRoot = Split-Path -Parent $installerDir
$statePath = Join-Path $appRoot 'install.json'
$state = $null
if (Test-Path -LiteralPath $statePath) {
    try {
        $state = Get-Content -LiteralPath $statePath -Raw -Encoding UTF8 | ConvertFrom-Json
    } catch {
        Write-Host '安装状态文件无法读取，将按当前硬件重新检测。' -ForegroundColor Yellow
    }
}

$architecture = $null
$ramMb = 0
$coreCount = [Environment]::ProcessorCount
$isLowMemory = [bool]$LowMemory
if ($null -ne $state) {
    if ($state.architecture) { $architecture = [string]$state.architecture }
    if ($state.total_memory_mb) { $ramMb = [int]$state.total_memory_mb }
    if ($state.low_memory -eq $true) { $isLowMemory = $true }
}
if ([string]::IsNullOrWhiteSpace($architecture)) {
    $architecture = Resolve-WindowsArchitecture
}
if ($ramMb -le 0) {
    $ramMb = Get-TotalMemoryMb
}
if ($null -eq $state -and -not $LowMemory) {
    if (($ramMb -gt 0 -and $ramMb -lt 8192) -or $coreCount -lt 3) {
        $isLowMemory = $true
    }
}

$runtimeDir = Join-Path (Join-Path $appRoot 'runtime') $architecture
$pythonExe = Join-Path (Join-Path $runtimeDir 'python') 'python.exe'
if (-not (Test-Path -LiteralPath $pythonExe)) {
    throw "找不到与当前处理器匹配的内置运行时（$architecture）。请重新完整解压安装包，或重新运行快速安装。"
}

if ($Port -eq 0) {
    if (Test-TcpPortAvailable -Candidate 8000) {
        $Port = 8000
    } else {
        $probe = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, 0)
        $probe.Start()
        $Port = ([System.Net.IPEndPoint]$probe.LocalEndpoint).Port
        $probe.Stop()
    }
} elseif (-not (Test-TcpPortAvailable -Candidate $Port)) {
    throw "指定端口 $Port 已被占用，请关闭占用该端口的程序，或不要传入 -Port 让启动器自动选择空闲端口。"
}

$env:ACCOUNTING_HOST = '127.0.0.1'
$env:ACCOUNTING_PORT = [string]$Port
$env:ACCOUNTING_LOW_MEMORY = if ($isLowMemory) { '1' } else { '0' }
$env:ACCOUNTING_FRONTEND_DIR = Join-Path (Join-Path $appRoot 'frontend') 'dist'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONDONTWRITEBYTECODE = '1'

$url = "http://127.0.0.1:$Port/"
$modeText = if ($isLowMemory) { '低内存模式（单进程、低并发）' } else { '标准模式（单进程）' }
$ramText = if ($ramMb -gt 0) { "$ramMb MB" } else { '未知' }
$archLabel = if ($architecture -eq 'win_amd64') { 'AMD64 / x64' } else { 'ARM64' }

Write-Host '衡账 · 本地小微记账' -ForegroundColor Green
Write-Host "访问地址：$url"
Write-Host "处理器架构：$archLabel；逻辑核心：$coreCount；物理内存：$ramText"
Write-Host "运行配置：$modeText"
Write-Host '本服务只监听 127.0.0.1；关闭本窗口或按 Ctrl+C 即可退出。'
Write-Host ''

if (-not $NoBrowser) {
    $browserCommand = "Start-Sleep -Milliseconds 1200; Start-Process '$url'"
    try {
        Start-Process -FilePath 'powershell.exe' -WindowStyle Hidden -ArgumentList @(
            '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', $browserCommand
        ) | Out-Null
    } catch {
        Write-Host "未能自动打开浏览器，请手动访问：$url" -ForegroundColor Yellow
    }
}

Push-Location (Join-Path $appRoot 'backend-py')
try {
    & $pythonExe -m app
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
