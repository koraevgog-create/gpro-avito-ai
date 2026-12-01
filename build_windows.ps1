$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
python -m pip install --upgrade pip
python -m pip install -r requirements-build.txt
python -m compileall -q GPRO_Avito_AI_MVP studio.py pro.py nextgen.py vault.py desktop.py tests
if ($LASTEXITCODE -ne 0) { throw 'Syntax validation failed' }
python -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { throw 'Regression tests failed: release blocked' }
python -m PyInstaller --onefile --noconsole --clean --name GPRO_Avito_AI --paths GPRO_Avito_AI_MVP desktop.py
if ($LASTEXITCODE -ne 0 -or !(Test-Path 'dist\GPRO_Avito_AI.exe')) { throw 'EXE build failed' }
$iss = 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe'
if (Test-Path $iss) {
    & $iss GPRO_Avito_AI.iss
    if ($LASTEXITCODE -ne 0) { throw 'Inno Setup build failed' }
}
if (!(Test-Path 'installer\GPRO_Avito_AI_Setup_v0.5.exe')) { throw 'Setup.exe not found' }
Write-Host 'GPRO Avito AI 0.5 installer built successfully'
