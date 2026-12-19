; "GA Mod Manager.exe": starts the manager with the Python packed beside it.
Unicode true
!include "FileFunc.nsh"
!define VER "1.0.2"
Name "GA Mod Manager"
OutFile "GA Mod Manager.exe"
Icon "app\GA_logo.ico"
RequestExecutionLevel user
SilentInstall silent
VIProductVersion "${VER}.0"
VIAddVersionKey "ProductName" "GA Mod Manager"
VIAddVersionKey "FileDescription" "GA Mod Manager"
VIAddVersionKey "FileVersion" "${VER}"
VIAddVersionKey "ProductVersion" "${VER}"
VIAddVersionKey "CompanyName" "gassemalkier"
VIAddVersionKey "LegalCopyright" "gassemalkier"
Section
  SetOutPath "$EXEDIR\ModManager"
  ${GetParameters} $0
  StrCmp $0 "" start
    ; a Nexus "Mod Manager Download" link: the browser shows this program's name, "GA Mod Manager"
    Exec '"$EXEDIR\python\pythonw.exe" "$EXEDIR\ModManager\nxm.py" $0'
    Goto done
  start:
  Exec '"$EXEDIR\python\pythonw.exe" "$EXEDIR\ModManager\app.py"'
  done:
SectionEnd
