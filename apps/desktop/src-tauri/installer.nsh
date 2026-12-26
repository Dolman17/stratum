; Recordings that the server has not confirmed are never deleted silently.
!macro NSIS_HOOK_PREUNINSTALL
  ${If} ${FileExists} "$LOCALAPPDATA\uk.stratum.desktop\spool\*.*"
    MessageBox MB_YESNO|MB_ICONEXCLAMATION|MB_DEFBUTTON2 "Recordings may still be waiting to upload on this computer. Uninstalling keeps them, encrypted, in $LOCALAPPDATA\uk.stratum.desktop\spool. To upload them, choose No and open Settings, Windows app.$\n$\nUninstall now?" /SD IDYES IDYES +2
    Abort
  ${EndIf}
!macroend
