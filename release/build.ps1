param([string]$Version = '1.0.5', [string]$ClassroomWorkbook)
$ErrorActionPreference = 'Stop'
if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw 'Expected a numeric major.minor.patch version' }
$root = Split-Path $PSScriptRoot -Parent
Push-Location $root
try {
    $cache = Join-Path $root '.build'
    $dist = Join-Path $root 'dist'
    New-Item -ItemType Directory -Force -Path $cache,$dist | Out-Null
    $python = Join-Path $cache 'venv/Scripts/python.exe'
    if (!(Test-Path $python)) { python -m venv (Join-Path $cache 'venv'); if ($LASTEXITCODE) { throw 'venv failed' } }
    & $python -m pip install --disable-pip-version-check 'pyinstaller==6.22.3' 'openpyxl==3.1.5'
    if ($LASTEXITCODE) { throw 'Build dependencies failed' }
    $wix = Join-Path $cache 'wix'
    if (!(Test-Path (Join-Path $wix 'candle.exe'))) {
        $zip = Join-Path $cache 'wix314-binaries.zip'
        Invoke-WebRequest -UseBasicParsing 'https://github.com/wixtoolset/wix3/releases/download/wix3141rtm/wix314-binaries.zip' -OutFile $zip
        if ((Get-FileHash $zip).Hash -ne '6AC824E1642D6F7277D0ED7EA09411A508F6116BA6FAE0AA5F2C7DAA2FF43D31') { throw 'WiX checksum mismatch' }
        Expand-Archive -LiteralPath $zip -DestinationPath $wix -Force
    }
    & $python -c "from pathlib import Path; import sys,shutil; shutil.copyfile(Path(sys.base_prefix)/'LICENSE.txt',Path('.build')/'Python-LICENSE.txt')"
    if ($LASTEXITCODE) { throw 'Python license copy failed' }
    $assets = @()
    foreach ($page in 'home.html','index.html','app.js','style.css') { $assets += @('--add-data', ((Join-Path $root "src/$page") + ';src')) }
    $assets += @('--add-data', ((Join-Path $root 'resources') + ';resources'), '--add-data', ((Join-Path $cache 'Python-LICENSE.txt') + ';licenses'))
    & $python -m PyInstaller --noconfirm --onefile --windowed --name GoldenTriangle --icon (Join-Path $root 'resources/app.ico') --distpath $dist --workpath (Join-Path $cache 'pyi') --specpath $cache --copy-metadata openpyxl --copy-metadata et-xmlfile @assets desktop.py
    if ($LASTEXITCODE) { throw 'Executable build failed' }
    function Write-Installer([string]$flavor, [string[]]$defines) {
        $obj = Join-Path $cache "installer-$flavor.wixobj"
        & (Join-Path $wix 'candle.exe') -nologo -arch x64 "-dReleaseVersion=$Version" @defines -out $obj release/installer.wxs
        if ($LASTEXITCODE) { throw 'WiX compile failed' }
        $msi = Join-Path $dist "GoldenTriangle-$Version-$flavor.msi"
        & (Join-Path $wix 'light.exe') -nologo -sval -spdb -out $msi $obj
        if ($LASTEXITCODE) { throw 'MSI link failed' }
        Get-FileHash $msi | Format-List
    }
    Write-Installer 'windows-x64' @()
    if ($ClassroomWorkbook) {
        $inputFile = (Resolve-Path -LiteralPath $ClassroomWorkbook).Path
        & $python -c "from openpyxl import load_workbook; import sys; w=load_workbook(sys.argv[1],read_only=True); assert w['逐笔成交样本'].max_row==29634 and w['历史日线'].max_row==4863; w.close()" $inputFile
        if ($LASTEXITCODE) { throw 'The classroom installer requires the complete frozen workbook' }
        Write-Installer 'classroom-x64' @("-dClassroomWorkbook=$inputFile")
    }
} finally { Pop-Location }
