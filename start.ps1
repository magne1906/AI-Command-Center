$OutputEncoding = [System.Text.Encoding]::UTF8
Set-Location -Path $PSScriptRoot
Write-Host "Starting AI Command Center (Antigravity · Cursor · Qwen) -> http://127.0.0.1:8765" -ForegroundColor Cyan
python .\main.py --open
