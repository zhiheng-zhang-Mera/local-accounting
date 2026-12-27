[CmdletBinding()]
param(
    [string]$InstallDir = '',
    [switch]$NoShortcuts,
    [switch]$NoLaunch,
    [switch]$LowMemory
)

$ErrorActionPreference = 'Stop'
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
} catch { }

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
    throw '仅支持 64 位 Windows（AMD64/x64 或 ARM64）；当前主机处理器架构不受支持。'
}

function Get-HardwareProfile {
    $ramMb = 0
    $cores = [Environment]::ProcessorCount
    try {
        $computer = Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction Stop
        if ($computer.TotalPhysicalMemory -gt 0) {
            $ramMb = [int][Math]::Round($computer.TotalPhysicalMemory / 1MB)
        }
    } catch { }
    if ($ramMb -le 0) {
        try {
            $os = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction Stop
            if ($os.TotalVisibleMemorySize -gt 0) {
                $ramMb = [int][Math]::Round($os.TotalVisibleMemorySize / 1KB)
            }
        } catch { }
    }
    return [pscustomobject]@{ RamMb = $ramMb; Cores = $cores }
}

function Get-WindowsBuildNumber {
    try {
        $os = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction Stop
        return [int]$os.BuildNumber
    } catch {
        return [Environment]::OSVersion.Version.Build
    }
}

function New-Shortcut {
    param(
        [string]$LinkPath,
        [string]$TargetPath,
        [string]$WorkingDirectory,
        [string]$Description
    )
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($LinkPath)
    $shortcut.TargetPath = $TargetPath
    $shortcut.WorkingDirectory = $WorkingDirectory
    $shortcut.Description = $Description
    $shortcut.WindowStyle = 1
    $shortcut.Save()
}

try {
    $packageRoot = Split-Path -Parent $PSScriptRoot
    $configPath = Join-Path $PSScriptRoot 'runtime-config.json'
    $config = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json

    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
        throw '衡账快速安装包仅支持 Windows。'
    }
    $architecture = Resolve-WindowsArchitecture
    $architectureLabel = if ($architecture -eq 'win_amd64') { 'AMD64 / x64' } else { 'ARM64' }
    $buildNumber = Get-WindowsBuildNumber
    if ($buildNumber -lt [int]$config.minimum_windows_build) {
        throw "当前 Windows 版本过旧（内部版本 $buildNumber），至少需要 64 位 Windows 10 1809（17763）。"
    }
    $runtimeSource = Join-Path (Join-Path $packageRoot 'runtime') $architecture
    $pythonSource = Join-Path (Join-Path $runtimeSource 'python') 'python.exe'
    if (-not (Test-Path -LiteralPath $pythonSource)) {
        throw "安装包缺少 $architecture 的内置运行时，请重新下载或完整解压。"
    }

    if ([string]::IsNullOrWhiteSpace($InstallDir)) {
        if ([string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
            throw '无法确定当前用户的本地应用目录，请手动指定 -InstallDir。'
        }
        $InstallDir = Join-Path (Join-Path $env:LOCALAPPDATA 'HengZhang') 'app'
    }
    $InstallDir = [System.IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
    if ($InstallDir -notmatch '^[A-Za-z]:\\') {
        throw '安装目录必须位于本机磁盘（例如 C:\Users\你的用户名\AppData\Local\HengZhang\app）。'
    }
    $driveRoot = [System.IO.Path]::GetPathRoot($InstallDir)
    $freeBytes = (New-Object System.IO.DriveInfo($driveRoot)).AvailableFreeSpace
    $requiredBytes = [int64]$config.minimum_free_disk_mb * 1MB
    if ($freeBytes -lt $requiredBytes) {
        $freeMb = [int][Math]::Round($freeBytes / 1MB)
        throw "安装盘可用空间不足：需要至少 $($config.minimum_free_disk_mb) MB，当前约 $freeMb MB。"
    }

    $hardware = Get-HardwareProfile
    $isLowMemory = [bool]$LowMemory
    if (-not $LowMemory) {
        if (($hardware.RamMb -gt 0 -and $hardware.RamMb -lt [int]$config.low_memory_below_mb) -or $hardware.Cores -lt [int]$config.low_memory_below_cores) {
            $isLowMemory = $true
        }
    }

    Write-Host '衡账快速安装程序' -ForegroundColor Green
    Write-Host "安装包版本：$($config.package_version)；内置 Python：$($config.python_version)"
    Write-Host "处理器架构：$architectureLabel；逻辑核心：$($hardware.Cores)；物理内存：$($hardware.RamMb) MB"
    Write-Host "安装位置：$InstallDir"
    Write-Host "运行配置：$(if ($isLowMemory) { '低内存模式（单进程、低并发、关闭访问日志）' } else { '标准模式（单进程）' })"
    Write-Host ''

    & $pythonSource -c "import fastapi, pydantic_core, openpyxl" 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw "内置运行时自检失败。请确认安装包完整，且没有被安全软件拦截或跨架构错误解压。"
    }

    if (Test-Path -LiteralPath $InstallDir) {
        $existing = @(Get-ChildItem -LiteralPath $InstallDir -Force)
        if ($existing.Count -gt 0 -and -not (Test-Path -LiteralPath (Join-Path $InstallDir 'install.json'))) {
            throw "目标目录非空且不是衡账安装目录：$InstallDir。请改用空目录，或先手动确认旧文件。"
        }
        foreach ($item in $existing) {
            if ($item.Name -eq 'data') { continue }
            Remove-Item -LiteralPath $item.FullName -Recurse -Force
        }
    } else {
        New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    }

    Write-Host '正在复制程序与内置运行时……'
    $copyItems = @(
        'backend-py', 'contracts', 'seeds', 'frontend', 'installer',
        'README.md', 'AGENT_WORKBOOK.txt', '使用说明.txt', '启动衡账.cmd', 'hengzhang.exe'
    )
    foreach ($name in $copyItems) {
        $source = Join-Path $packageRoot $name
        if (-not (Test-Path -LiteralPath $source)) {
            throw "安装包不完整，缺少：$name"
        }
        Copy-Item -LiteralPath $source -Destination $InstallDir -Recurse -Force
    }
    $targetRuntime = Join-Path (Join-Path $InstallDir 'runtime') $architecture
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $targetRuntime) | Out-Null
    Copy-Item -LiteralPath $runtimeSource -Destination $targetRuntime -Recurse -Force

    $installedPython = Join-Path (Join-Path $targetRuntime 'python') 'python.exe'
    & $installedPython -c "import fastapi, pydantic_core, openpyxl" 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw '安装后的运行时自检失败，请重新运行安装程序。'
    }

    $state = [ordered]@{
        package = '衡账'
        version = [string]$config.package_version
        api_version = '1.1.0'
        schema_version = '3'
        architecture = $architecture
        python_version = [string]$config.python_version
        launcher = 'hengzhang.exe'
        launcher_version = [string]$config.launcher_version
        low_memory = $isLowMemory
        total_memory_mb = $hardware.RamMb
        logical_cores = $hardware.Cores
        installed_at = (Get-Date).ToString('o')
        install_dir = $InstallDir
    }
    $state | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $InstallDir 'install.json') -Encoding UTF8

    if (-not $NoShortcuts) {
        $launcher = Join-Path $InstallDir '启动衡账.cmd'
        try {
            $desktop = [Environment]::GetFolderPath('Desktop')
            if ($desktop) {
                New-Shortcut -LinkPath (Join-Path $desktop '衡账.lnk') -TargetPath $launcher -WorkingDirectory $InstallDir -Description '衡账 · 本地小微记账'
            }
        } catch {
            Write-Host "桌面快捷方式创建失败，不影响使用：$($_.Exception.Message)" -ForegroundColor Yellow
        }
        try {
            $programs = [Environment]::GetFolderPath('Programs')
            if ($programs) {
                New-Shortcut -LinkPath (Join-Path $programs '衡账.lnk') -TargetPath $launcher -WorkingDirectory $InstallDir -Description '衡账 · 本地小微记账'
            }
        } catch {
            Write-Host "开始菜单快捷方式创建失败，不影响使用：$($_.Exception.Message)" -ForegroundColor Yellow
        }
    }

    Write-Host ''
    Write-Host '安装完成。' -ForegroundColor Green
    if (-not $NoShortcuts) {
        Write-Host '已创建桌面和开始菜单快捷方式“衡账”。'
    } else {
        Write-Host '已跳过快捷方式创建（-NoShortcuts）。'
    }
    Write-Host '以后双击“衡账”即可使用；程序不会注册为系统服务，也不会常驻后台。'

    if (-not $NoLaunch) {
        Start-Process -FilePath (Join-Path $InstallDir '启动衡账.cmd') -WorkingDirectory $InstallDir | Out-Null
    }
    exit 0
} catch {
    Write-Host ''
    Write-Host "安装失败：$($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
