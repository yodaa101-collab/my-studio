# My Studio - "Will it run on my PC?" checker
#
# Read-only: it only looks at your hardware and Windows. It changes nothing,
# installs nothing and sends nothing anywhere (no internet connection is used).
#
# How to run (Windows 10 or 11):
#   1. Download Check-MyPC.ps1 from the My Studio GitHub page.
#   2. Right-click the file and choose "Run with PowerShell".
#      If Windows asks about the execution policy, answer Y for this one run, or open PowerShell and run:
#      powershell -ExecutionPolicy Bypass -File "$HOME\Downloads\Check-MyPC.ps1"

param(
    [switch]$NoPause,      # do not wait for Enter at the end (for scripts and tests)
    [switch]$LibraryOnly   # only load the functions (used by the self-test)
)

# ---------- thresholds (change here, the self-test reads the same values) ----------
$Script:Need = @{
    RamGoodGB  = 31     # 32 GB machines report about 31.6 GB usable
    RamMinGB   = 15     # 16 GB machines: untested, Fast mode only
    DiskGoodGB = 100    # models are about 75 GB plus AI Playground and working space
    DiskMinGB  = 60
    Win11Build = 22000
}

function Get-PcFacts {
    $os  = Get-CimInstance Win32_OperatingSystem
    $cs  = Get-CimInstance Win32_ComputerSystem
    $ram = (Get-CimInstance Win32_PhysicalMemory -ErrorAction SilentlyContinue | Measure-Object Capacity -Sum).Sum
    if (-not $ram) { $ram = $cs.TotalPhysicalMemory }
    $sysDrive = $env:SystemDrive.TrimEnd(':')
    $drive = Get-PSDrive $sysDrive -ErrorAction SilentlyContinue
    $ap = Join-Path $env:LOCALAPPDATA 'Programs\AI Playground'
    $apExe = Join-Path $ap 'AI Playground.exe'
    [pscustomobject]@{
        OsName      = $os.Caption
        OsBuild     = [int]$os.BuildNumber
        Is64Bit     = [Environment]::Is64BitOperatingSystem
        RamGB       = [math]::Round($ram / 1GB, 1)
        Gpus        = @(Get-CimInstance Win32_VideoController | ForEach-Object { "$($_.Name)|$($_.DriverVersion)" })
        CpuName     = (Get-CimInstance Win32_Processor | Select-Object -First 1).Name.Trim()
        FreeDiskGB  = if ($drive) { [math]::Round($drive.Free / 1GB) } else { 0 }
        SystemDrive = "$sysDrive`:"
        AiPlayground = if (Test-Path $apExe) { (Get-Item $apExe).VersionInfo.ProductVersion } else { $null }
        ComfyUI      = Test-Path (Join-Path $ap 'resources\ComfyUI')
    }
}

# Pure function: turns facts into checks. No hardware access, so it can be tested.
function Get-PcVerdict($f) {
    $checks = New-Object System.Collections.Generic.List[object]
    function Add($area, $level, $text) { $checks.Add([pscustomobject]@{ Area = $area; Level = $level; Text = $text }) }

    # Windows
    if (-not $f.Is64Bit) { Add 'Windows' 'NO' "$($f.OsName) is 32-bit. My Studio needs 64-bit Windows." }
    elseif ($f.OsBuild -lt $Script:Need.Win11Build) { Add 'Windows' 'WARN' "$($f.OsName) (build $($f.OsBuild)). My Studio is tested on Windows 11 only; Windows 10 may work but is untested." }
    else { Add 'Windows' 'OK' "$($f.OsName), 64-bit (build $($f.OsBuild))." }

    # Memory
    if ($f.RamGB -ge $Script:Need.RamGoodGB) { Add 'Memory' 'OK' "$($f.RamGB) GB RAM. Enough for every tool, including Advanced Edit." }
    elseif ($f.RamGB -ge $Script:Need.RamMinGB) { Add 'Memory' 'WARN' "$($f.RamGB) GB RAM. Untested: expect Fast mode only, and Advanced Edit (Qwen) will not have enough memory. 32 GB is recommended." }
    else { Add 'Memory' 'NO' "$($f.RamGB) GB RAM. Too little for these AI models; 32 GB is recommended, 16 GB is the bare minimum." }

    # Graphics
    $names = @($f.Gpus | ForEach-Object { ($_ -split '\|')[0] })
    $arc = @($f.Gpus | Where-Object { $_ -match 'Arc' })
    if ($arc.Count) {
        $n, $d = $arc[0] -split '\|'
        Add 'Graphics' 'OK' "$n (driver $d). Keep the Intel graphics driver up to date."
    } elseif ($names -match 'Intel') {
        Add 'Graphics' 'NO' "$($names -join ', '). This Intel graphics is not Intel Arc. My Studio uses Intel AI Playground, which needs Intel Arc graphics (Arc graphics cards, or Intel Core Ultra laptops with Arc graphics)."
    } elseif ($names -match 'Basic Display') {
        Add 'Graphics' 'WARN' "No graphics driver is installed (Microsoft Basic Display Adapter). Install your PC maker's graphics driver, then run this check again."
    } else {
        Add 'Graphics' 'NO' "$($names -join ', '). My Studio currently supports Intel Arc graphics only."
    }

    # Disk
    if ($f.FreeDiskGB -ge $Script:Need.DiskGoodGB) { Add 'Disk space' 'OK' "$($f.FreeDiskGB) GB free on $($f.SystemDrive). The models need about 75 GB." }
    elseif ($f.FreeDiskGB -ge $Script:Need.DiskMinGB) { Add 'Disk space' 'WARN' "$($f.FreeDiskGB) GB free on $($f.SystemDrive). Tight: the models need about 75 GB. Free up space first, ideally 100 GB or more." }
    else { Add 'Disk space' 'NO' "$($f.FreeDiskGB) GB free on $($f.SystemDrive). Not enough: the models need about 75 GB." }

    # Intel AI Playground (a setup step, never a blocker)
    if ($f.AiPlayground -and $f.ComfyUI) { Add 'AI Playground' 'OK' "Intel AI Playground $($f.AiPlayground) is installed with its ComfyUI backend." }
    elseif ($f.AiPlayground) { Add 'AI Playground' 'INFO' "Intel AI Playground $($f.AiPlayground) is installed, but its ComfyUI backend is not set up yet. Open AI Playground and finish its ComfyUI setup." }
    else { Add 'AI Playground' 'INFO' 'Intel AI Playground is not installed yet. That is step 1 of the My Studio install guide (free, from Intel).' }

    $overall = if ($checks.Level -contains 'NO') { 'NO' } elseif ($checks.Level -contains 'WARN') { 'WARN' } else { 'OK' }
    [pscustomobject]@{ Overall = $overall; Checks = $checks; Cpu = $f.CpuName }
}

function Show-PcVerdict($v) {
    $colour = @{ OK = 'Green'; WARN = 'Yellow'; NO = 'Red'; INFO = 'Cyan' }
    $label  = @{ OK = '[ OK ]'; WARN = '[WARN]'; NO = '[ NO ]'; INFO = '[INFO]' }
    Write-Host ''
    Write-Host '  My Studio - Will it run on my PC?' -ForegroundColor White
    Write-Host '  ---------------------------------'
    Write-Host "  Processor: $($v.Cpu)"
    Write-Host ''
    foreach ($c in $v.Checks) {
        Write-Host ("  {0} {1,-14}" -f $label[$c.Level], $c.Area) -ForegroundColor $colour[$c.Level] -NoNewline
        Write-Host " $($c.Text)"
    }
    Write-Host ''
    switch ($v.Overall) {
        'OK'   { Write-Host '  RESULT: Your PC is ready for My Studio.' -ForegroundColor Green }
        'WARN' { Write-Host '  RESULT: My Studio should run, with the limits marked WARN above.' -ForegroundColor Yellow }
        'NO'   { Write-Host '  RESULT: This PC is not suitable for My Studio (see the lines marked NO).' -ForegroundColor Red }
    }
    Write-Host ''
    Write-Host '  This check only read your hardware details. Nothing was changed or sent anywhere.'
}

if ($LibraryOnly) { return }
$verdict = Get-PcVerdict (Get-PcFacts)
Show-PcVerdict $verdict
if (-not $NoPause) { Write-Host ''; Read-Host '  Press Enter to close' | Out-Null }
exit @{ OK = 0; WARN = 1; NO = 2 }[$verdict.Overall]
