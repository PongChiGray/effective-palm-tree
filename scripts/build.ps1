$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot

if (-not (Test-Path '.venv\Scripts\python.exe')) {
    throw 'Create the virtual environment first: python -m venv .venv'
}

& .\.venv\Scripts\python.exe -m pip install -e '.[build]'
& .\.venv\Scripts\pyinstaller.exe --noconfirm --clean --onefile --windowed `
    --name FgoMuMuAssistant --paths src src\fgo_assistant\gui_entry.py

# The exe resolves its project root from its own directory when frozen.
# Keep these directories beside it so templates and user strategies remain editable.
$output = Join-Path $projectRoot 'dist'
Copy-Item assets, profiles, strategies, scripts, docs, knowledge -Destination $output -Recurse -Force

Write-Output "Build complete: $projectRoot\dist\FgoMuMuAssistant.exe"
