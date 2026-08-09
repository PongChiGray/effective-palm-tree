$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot

if (-not (Test-Path '.venv\Scripts\python.exe')) {
    throw '请先执行：python -m venv .venv'
}

& .\.venv\Scripts\python.exe -m pip install -e '.[build]'
& .\.venv\Scripts\pyinstaller.exe --noconfirm --clean --windowed --name FgoMuMuAssistant --paths src src\fgo_assistant\gui_entry.py

$output = Join-Path $projectRoot 'dist\FgoMuMuAssistant'
Copy-Item assets, profiles, strategies -Destination $output -Recurse -Force

Write-Output "已生成：$projectRoot\dist\FgoMuMuAssistant\FgoMuMuAssistant.exe"
