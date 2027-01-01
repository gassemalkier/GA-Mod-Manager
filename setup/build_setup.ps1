# Builds GA_Mod_Manager_v1.0.4_Setup.exe. Needs NSIS (makensis.exe) and a trimmed Python folder.
# Usage:  powershell -File build_setup.ps1 -Nsis "C:\path\makensis.exe" -Python "C:\path\python_folder"
param([Parameter(Mandatory)][string]$Nsis, [Parameter(Mandatory)][string]$Python)
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $here
$b = Join-Path $here 'build'
Remove-Item $b -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force "$b\app" | Out-Null
Copy-Item $Python "$b\python" -Recurse
$files = 'app.py','mod_updates.py','engine.py','extras.py','game.py','helpers.py','nexus.py','nxm.py','paths.py','popup_win.py','update.py','ui.html','popup.html','GA_logo.ico','README.txt','Start_GA_Mod_Manager.bat'
foreach ($f in $files) { Copy-Item (Join-Path $root $f) "$b\app\" }
New-Item -ItemType File "$b\app\installed.flag" | Out-Null   # tells the program it is installed (data goes to %LOCALAPPDATA%)
Copy-Item "$here\*.nsi" $b
Push-Location $b
& $Nsis launcher.nsi
& $Nsis setup.nsi
Pop-Location
Write-Host "Built: $b\GA_Mod_Manager_v1.0.4_Setup.exe"
