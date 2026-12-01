$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
python -m pip install --upgrade pip
python -m pip install -r requirements-build.txt
python -m unittest discover -s tests -v
python -m PyInstaller --onefile --noconsole --clean --name GPRO_Avito_AI --paths GPRO_Avito_AI_MVP --hidden-import studio desktop.py
if (!(Test-Path 'dist\GPRO_Avito_AI.exe')) { throw 'EXE не создан' }
$iss = 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe'
if (Test-Path $iss) {
    & $iss GPRO_Avito_AI.iss
    if ($LASTEXITCODE -ne 0) { throw 'Ошибка сборки установщика Inno Setup' }
}
Write-Host 'Готово: dist\GPRO_Avito_AI.exe'
if (Test-Path 'installer\GPRO_Avito_AI_Setup_v0.3.exe') {
    Write-Host 'Установщик: installer\GPRO_Avito_AI_Setup_v0.3.exe'
}
