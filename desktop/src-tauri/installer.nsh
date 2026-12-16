!macro NSIS_HOOK_PREINSTALL
  ${If} ${FileExists} "$INSTDIR\portable.flag"
  ${OrIf} ${FileExists} "$INSTDIR\data\*.*"
    MessageBox MB_OK|MB_ICONSTOP "这里已有便携版或用户数据。请重新运行安装程序，选择其他目录。" /SD IDOK
    Abort
  ${EndIf}
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  ; Never allow unattended data deletion, including /DELETEAPPDATA.
  ${If} $DeleteAppDataCheckboxState = 1
    StrCpy $DeleteAppDataCheckboxState 0
    ${IfNot} ${Silent}
    ${AndIf} $UpdateMode != 1
    ${AndIf} $PassiveMode != 1
      MessageBox MB_YESNO|MB_DEFBUTTON2|MB_ICONEXCLAMATION "永久删除本机标准版的卡库、历史记录、设置和缓存？此操作无法撤销。选择否将仅卸载程序。" IDNO keepData
      StrCpy $DeleteAppDataCheckboxState 1
      keepData:
    ${EndIf}
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTINSTALL
  ; Notify Explorer about replaced icons without clearing the system cache.
  ; SHCNE_UPDATEITEM, SHCNF_PATHW | SHCNF_FLUSHNOWAIT
  System::Call 'shell32::SHChangeNotify(i 0x2000, i 0x2005, w "$INSTDIR\${MAINBINARYNAME}.exe", p 0)'
  System::Call 'shell32::SHChangeNotify(i 0x2000, i 0x2005, w "$INSTDIR\uninstall.exe", p 0)'
  System::Call 'shell32::SHChangeNotify(i 0x2000, i 0x2005, w "$SMPROGRAMS\${PRODUCTNAME}.lnk", p 0)'
  System::Call 'shell32::SHChangeNotify(i 0x2000, i 0x2005, w "$DESKTOP\${PRODUCTNAME}.lnk", p 0)'
!macroend
