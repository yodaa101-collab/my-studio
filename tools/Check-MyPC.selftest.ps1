# Self-test for Check-MyPC.ps1: feeds made-up PCs to the verdict logic (no real hardware is read),
# then runs the real check once on this PC to make sure it completes.
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Check-MyPC.ps1') -LibraryOnly

$pass = 0; $fail = 0
function Check($name, $cond) {
    if ($cond) { $script:pass++ } else { $script:fail++; Write-Host "FAIL: $name" -ForegroundColor Red }
}
function Pc([hashtable]$o) {
    $base = @{ OsName = 'Microsoft Windows 11 Home'; OsBuild = 26100; Is64Bit = $true; RamGB = 31.6
               Gpus = @('Intel(R) Arc(TM) Graphics|32.0.101.9175'); CpuName = 'Test CPU'; FreeDiskGB = 400
               SystemDrive = 'C:'; AiPlayground = '3.3.0.0'; ComfyUI = $true }
    foreach ($k in $o.Keys) { $base[$k] = $o[$k] }
    [pscustomobject]$base
}
function Level($v, $area) { ($v.Checks | Where-Object Area -eq $area).Level }

$v = Get-PcVerdict (Pc @{})
Check 'reference laptop is ready' ($v.Overall -eq 'OK')
Check 'five areas checked' ($v.Checks.Count -eq 5)

$v = Get-PcVerdict (Pc @{ RamGB = 15.7 })
Check '16 GB is WARN' ((Level $v 'Memory') -eq 'WARN' -and $v.Overall -eq 'WARN')
$v = Get-PcVerdict (Pc @{ RamGB = 7.8 })
Check '8 GB is NO' ((Level $v 'Memory') -eq 'NO' -and $v.Overall -eq 'NO')

$v = Get-PcVerdict (Pc @{ Gpus = @('Intel(R) Iris(R) Xe Graphics|31.0.101.5186') })
Check 'Iris Xe is NO' ((Level $v 'Graphics') -eq 'NO')
$v = Get-PcVerdict (Pc @{ Gpus = @('NVIDIA GeForce RTX 4070|32.0.15.6094') })
Check 'NVIDIA only is NO' ((Level $v 'Graphics') -eq 'NO')
$v = Get-PcVerdict (Pc @{ Gpus = @('NVIDIA GeForce RTX 4070|1', 'Intel(R) Arc(TM) A770 Graphics|2') })
Check 'Arc next to NVIDIA is OK' ((Level $v 'Graphics') -eq 'OK')
$v = Get-PcVerdict (Pc @{ Gpus = @('Microsoft Basic Display Adapter|10.0') })
Check 'no driver is WARN' ((Level $v 'Graphics') -eq 'WARN')

$v = Get-PcVerdict (Pc @{ FreeDiskGB = 80 })
Check '80 GB disk is WARN' ((Level $v 'Disk space') -eq 'WARN')
$v = Get-PcVerdict (Pc @{ FreeDiskGB = 40 })
Check '40 GB disk is NO' ((Level $v 'Disk space') -eq 'NO')

$v = Get-PcVerdict (Pc @{ OsBuild = 19045; OsName = 'Microsoft Windows 10 Pro' })
Check 'Windows 10 is WARN' ((Level $v 'Windows') -eq 'WARN')
$v = Get-PcVerdict (Pc @{ Is64Bit = $false })
Check '32-bit is NO' ((Level $v 'Windows') -eq 'NO')

$v = Get-PcVerdict (Pc @{ AiPlayground = $null; ComfyUI = $false })
Check 'missing AI Playground is INFO, not a blocker' ((Level $v 'AI Playground') -eq 'INFO' -and $v.Overall -eq 'OK')
$v = Get-PcVerdict (Pc @{ ComfyUI = $false })
Check 'AI Playground without ComfyUI is INFO' ((Level $v 'AI Playground') -eq 'INFO')

# Real run on this PC: must finish and return 0, 1 or 2
$p = Start-Process powershell.exe -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$(Join-Path $PSScriptRoot 'Check-MyPC.ps1')`"", '-NoPause' -Wait -PassThru -NoNewWindow
Check 'real run finishes with exit 0/1/2' (@(0, 1, 2) -contains $p.ExitCode)

Write-Host "$pass/$($pass + $fail) checks passed"
if ($fail) { exit 1 }
