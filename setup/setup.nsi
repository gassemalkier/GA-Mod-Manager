; GA Mod Manager setup. Per-user install: no administrator needed.
Unicode true
!include "MUI2.nsh"
!define VER "1.0.3"
!define NAME "GA Mod Manager"
!define UNKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\GAModManager"
Name "${NAME} v${VER}"
OutFile "GA_Mod_Manager_v${VER}_Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\${NAME}"
InstallDirRegKey HKCU "${UNKEY}" "InstallLocation"
RequestExecutionLevel user
SetCompressor /SOLID lzma
!define MUI_ICON "app\GA_logo.ico"
!define MUI_UNICON "app\GA_logo.ico"
!define MUI_ABORTWARNING
VIProductVersion "${VER}.0"
VIAddVersionKey "ProductName" "${NAME}"
VIAddVersionKey "FileDescription" "${NAME} v${VER} Setup"
VIAddVersionKey "FileVersion" "${VER}"
VIAddVersionKey "ProductVersion" "${VER}"
VIAddVersionKey "CompanyName" "gassemalkier"
VIAddVersionKey "LegalCopyright" "gassemalkier"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Start ${NAME}"
!define MUI_FINISHPAGE_RUN_FUNCTION Launch
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Function Launch
  Exec '"$INSTDIR\${NAME}.exe"'
FunctionEnd

Section "Install"
  ; ask a running copy to close before files are replaced
  IfFileExists "$INSTDIR\ModManager\app.py" 0 +3
    ExecWait '"$INSTDIR\python\pythonw.exe" "$INSTDIR\ModManager\app.py" --quit'
    Sleep 1500
  ; only our own two folders are ever cleared
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\ModManager"
  SetOutPath "$INSTDIR\python"
  File /r "python\*.*"
  SetOutPath "$INSTDIR\ModManager"
  File "app\*.*"
  SetOutPath "$INSTDIR"
  File "${NAME}.exe"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  Delete "$DESKTOP\${NAME} v*.lnk"
  Delete "$SMPROGRAMS\${NAME} v*.lnk"
  CreateShortcut "$DESKTOP\${NAME}.lnk" "$INSTDIR\${NAME}.exe"
  CreateShortcut "$SMPROGRAMS\${NAME}.lnk" "$INSTDIR\${NAME}.exe"
  WriteRegStr HKCU "${UNKEY}" "DisplayName" "${NAME} v${VER}"
  WriteRegStr HKCU "${UNKEY}" "DisplayVersion" "${VER}"
  WriteRegStr HKCU "${UNKEY}" "Publisher" "gassemalkier"
  WriteRegStr HKCU "${UNKEY}" "DisplayIcon" "$INSTDIR\ModManager\GA_logo.ico"
  WriteRegStr HKCU "${UNKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNKEY}" "NoRepair" 1
SectionEnd

Section "Uninstall"
  ExecWait '"$INSTDIR\python\pythonw.exe" "$INSTDIR\ModManager\app.py" --uninstall'
  Sleep 1500
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\ModManager"
  Delete "$INSTDIR\${NAME}.exe"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$DESKTOP\${NAME} v*.lnk"
  Delete "$SMPROGRAMS\${NAME} v*.lnk"
  Delete "$DESKTOP\${NAME}.lnk"
  Delete "$SMPROGRAMS\${NAME}.lnk"
  DeleteRegKey HKCU "${UNKEY}"
  ; your data (backups, setups, removed mods) stays in %LOCALAPPDATA%\GA Mod Manager
SectionEnd
