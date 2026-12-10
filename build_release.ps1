param(
    [ValidatePattern('^\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?$')]
    [string]$Version = '0.1.1',
    [string]$Python = (Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps\python.exe'),
    [string]$BuildRoot = (Join-Path $PSScriptRoot '.release-build')
)
$ErrorActionPreference = 'Stop'
$BuildRoot = [IO.Path]::GetFullPath($BuildRoot)
$stage = Join-Path $BuildRoot ([Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stage -Force | Out-Null
$zip = Join-Path $BuildRoot "MyStudio-$Version-win64.zip"
if (Test-Path -LiteralPath $zip) {
    throw "The release archive already exists. Use another build directory or version."
}

Push-Location $PSScriptRoot
try {
    & $Python -c "import struct, sys, PIL, PyInstaller; sys.exit(0 if struct.calcsize('P') == 8 and PyInstaller.__version__ == '6.22.3' else 1)"
    if ($LASTEXITCODE -ne 0) { throw 'Build requires 64-bit Python with Pillow and PyInstaller 6.22.3.' }
    & $Python -c "import sys; from PyInstaller.utils.hooks.tcl_tk import tcltk_info; sys.exit(0 if tcltk_info.available else 1)"
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller cannot detect Tcl/Tk in this interpreter.' }
    $argsList = @(
        '-m', 'PyInstaller', '--noconfirm', '--onedir', '--windowed', '--name', 'MyStudio',
        '--noupx', '--distpath', (Join-Path $stage 'dist'), '--workpath', (Join-Path $stage 'work'),
        '--specpath', $stage,
        '--add-data', (Join-Path $PSScriptRoot 'workflows;workflows'),
        '--add-data', (Join-Path $PSScriptRoot 'worker_isolation;worker_isolation'),
        '--add-data', (Join-Path $PSScriptRoot 'quality-benchmarks.json;.')
    )
    $workers = @(
        'qwen_staged_monitor.py', 'qwen_staged_common.py', 'release_backend.py',
        'studio_paths.py', 'studio_region.py', 'memguard.py', 'pose_preview.py', 'pose_geometry.py', 'qwen-stage0-pose.py',
        'qwen-stage1-encode.py', 'qwen-stage2-sample.py'
    )
    foreach ($file in $workers) { $argsList += @('--add-data', (Join-Path $PSScriptRoot "$file;.")) }
    $tclHome = & $Python -c "import pathlib, sys; print(pathlib.Path(sys.base_prefix)/'tcl')"
    if ($LASTEXITCODE -ne 0) { throw 'Failed to locate Tcl/Tk.' }
    foreach ($pair in @(@('tcl8.6', '_tcl_data'), @('tk8.6', '_tk_data'))) {
        $source = Join-Path $tclHome $pair[0]
        if (Test-Path -LiteralPath $source) {
            $argsList += @('--add-data', ($source + ';' + $pair[1]))
        }
    }
    & $Python @argsList my_studio.py
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }

    $app = Join-Path $stage 'dist\MyStudio'
    foreach ($file in @('starter-pack.json', 'README.md', 'LICENSE', 'THIRD-PARTY.md')) {
        Copy-Item -LiteralPath $file -Destination $app
    }
    $notices = Join-Path $app 'notices'
    New-Item -ItemType Directory -Path $notices | Out-Null
    $noticeFiles = & $Python -c "import importlib.metadata as m, pathlib, sys; d=m.distribution('Pillow'); print(pathlib.Path(sys.base_prefix)/'LICENSE.txt'); [print(d.locate_file(f)) for f in d.files if 'licenses' in f.parts]"
    if ($LASTEXITCODE -ne 0) { throw 'Failed to locate runtime notices.' }
    Copy-Item -LiteralPath $noticeFiles[0] -Destination (Join-Path $notices 'Python.txt')
    foreach ($file in ($noticeFiles | Select-Object -Skip 1)) {
        Copy-Item -LiteralPath $file -Destination (Join-Path $notices ('Pillow-' + [IO.Path]::GetFileName($file)))
    }
    $tclNotice = Join-Path $app '_internal\_tcl_data\license.terms'
    $tkNotice = Join-Path $app '_internal\_tk_data\license.terms'
    if ((!(Test-Path (Join-Path $app '_internal\_tkinter.pyd'))) -or
        (!(Test-Path (Join-Path $app '_internal\_tcl_data\init.tcl'))) -or
        (!(Test-Path (Join-Path $app '_internal\_tk_data\tk.tcl')))) {
        throw 'PyInstaller did not include Tcl/Tk. Check that tkinter starts in the build interpreter.'
    }
    if (Test-Path $tclNotice) { Copy-Item $tclNotice (Join-Path $notices 'Tcl.txt') }
    if (Test-Path $tkNotice) { Copy-Item $tkNotice (Join-Path $notices 'Tk.txt') }

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $stagedZip = Join-Path $stage 'MyStudio.zip'
    [IO.Compression.ZipFile]::CreateFromDirectory($app, $stagedZip, 'Optimal', $true)
    if ((Get-Item -LiteralPath $stagedZip).Length -gt 100000000) { throw 'The ZIP exceeds 100 MB.' }
    Move-Item -LiteralPath $stagedZip -Destination $zip
    $hash = Get-FileHash -LiteralPath $zip -Algorithm SHA256
    Write-Output ("{0} bytes, SHA-256 {1}, {2}" -f (Get-Item -LiteralPath $zip).Length, $hash.Hash, $zip)
}
finally {
    Pop-Location
}




