$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DesktopDir = [Environment]::GetFolderPath("Desktop")
if (-not $DesktopDir) {
    $DesktopDir = Join-Path $env:USERPROFILE "Desktop"
}
$ShortcutPath = Join-Path $DesktopDir "AI Command Center.lnk"
$TargetBat = Join-Path $ProjectDir "start.bat"
$IconPath = Join-Path $ProjectDir "static\icon.ico"

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $TargetBat
$Shortcut.WorkingDirectory = $ProjectDir
$Shortcut.Description = "AI Command Center (Antigravity, Cursor, Qwen)"
if (Test-Path $IconPath) {
    $Shortcut.IconLocation = "$IconPath,0"
}
$Shortcut.Save()
Write-Output "Shortcut created: $ShortcutPath"
