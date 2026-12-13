$OutputEncoding = [System.Text.Encoding]::UTF8
Set-Location -Path $PSScriptRoot
$env:AICC_SUPERVISED = "1"
Write-Host "Starting AI Command Center..." -ForegroundColor Cyan
python .\main.py --open
while ($LASTEXITCODE -eq 75) {
    Write-Host "Restarting AI Command Center..." -ForegroundColor Cyan
    python .\main.py
}
