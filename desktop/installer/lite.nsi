Unicode true
ManifestDPIAware true
RequestExecutionLevel user
SetCompressor zlib
SetDatablockOptimize off
CRCCheck force
SetOverwrite off
!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
!include "version.nsh"
!include "WordFunc.nsh"
!define HISTORY "Software\EasyTierOrbit\Installer"

!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\EasyTierOrbitLite"
!define RUNKEY "Software\Microsoft\Windows\CurrentVersion\Run"
!define EDGEKEY "Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
!define APP "easytier-orbit.exe"
!define BASE "$LOCALAPPDATA\Programs\EasyTier Orbit"

Name "EasyTier Orbit"
OutFile "OrbitBuilt.exe"
InstallDir "$LOCALAPPDATA\Programs\EasyTier Orbit"
BrandingText "EasyTier Orbit  ·  ${VERSION}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "EasyTier Orbit"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "EasyTier Orbit"
VIAddVersionKey "FileDescription" "EasyTier Orbit ${VERSION} x64 安装程序（含 WebView2）"

!define MUI_ICON "orbit.ico"
!define MUI_UNICON "orbit.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "安装 EasyTier Orbit"
!define MUI_WELCOMEPAGE_TEXT "Windows x64  ·  v${VERSION}$\r$\n$\r$\n支持首次安装、同版本修复和升级。重装会保留设置、设备身份和自行导入的内核，不能降级。$\r$\n$\r$\n内置 EasyTier、Wintun 和 WebView2 离线安装程序。缺少 WebView2 时将自动安装。VC++ x64 需单独安装，缺少时会提示。$\r$\n$\r$\n请先从托盘退出客户端。"
!define MUI_FINISHPAGE_TITLE "安装完成"
!define MUI_FINISHPAGE_TEXT "请在开始菜单中打开 EasyTier Orbit。$\r$\n$\r$\n原有设置和设备身份已保留，启动时可能恢复此前的连接。"
!define MUI_UNCONFIRMPAGE_TEXT_TOP "请先从托盘退出 EasyTier Orbit。卸载将移除 Orbit 和开始菜单快捷方式，保留用户配置、设备身份、自行导入的内核和其他文件。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_UNPAGE_FINISH
!insertmacro MUI_LANGUAGE "SimpChinese"

Var SetupMutex
!macro Stop code message
  SetErrorLevel ${code}
  IfSilent +2
    MessageBox MB_ICONSTOP|MB_OK "${message}  (${code})"
  Abort
!macroend

!macro Init
  ${IfNot} ${IsNativeAMD64}
    !insertmacro Stop 60 "需要 Windows x64"
  ${EndIf}
  SetShellVarContext current
  SetRegView 64
  StrCpy $INSTDIR "${BASE}"
  System::Call 'kernel32::CreateMutexW(p 0,i 0,w "Local\EasyTierOrbitLiteInstaller")p.r1 ?e'
  Pop $2
  StrCpy $SetupMutex $1
  ${If} $1 = 0
  ${OrIf} $2 = 183
    !insertmacro Stop 61 "请先完成另一个安装或卸载操作"
  ${EndIf}
!macroend

; Never walk a link or junction while installing or deleting the known payload.
!macro PlainDirectory path
  StrCpy $1 "${path}"
  System::Call 'kernel32::GetFileAttributesW(w r1)i.r2'
  IntOp $2 $2 & 0x410
  ${If} $2 <> 16
    !insertmacro Stop 62 "安装目录不可访问或包含目录链接"
  ${EndIf}
!macroend

Function .onInit
  !insertmacro Init
FunctionEnd
Function un.onInit
  !insertmacro Init
FunctionEnd

!macro CheckEdge hive
  ReadRegStr $0 ${hive} "${EDGEKEY}" "pv"
  ${If} $0 != ""
  ${AndIf} $0 != "0.0.0.0"
    StrLen $1 $0
    System::Call 'shlwapi::StrSpnW(w r0, w "0123456789.")i.r2'
    ${If} $1 = $2
      ${VersionCompare} "$0" "0.0.0.0" $3
      ${If} $3 == 1
        StrCpy $WebReady 1
        Goto found
      ${EndIf}
    ${EndIf}
  ${EndIf}
!macroend

Var VCReady
Var WebReady
Var WebExit

; Orbit is x64, while makensis emits an x86 loader. Inspect the native DLLs
; that the release executable actually imports, never the 32-bit copies.
Function DetectVC
  StrCpy $VCReady 0
  ClearErrors
  GetDLLVersion "$WINDIR\Sysnative\vcruntime140.dll" $0 $1
  IfErrors done
  GetDLLVersion "$WINDIR\Sysnative\vcruntime140_1.dll" $0 $1
  IfErrors done
  StrCpy $VCReady 1
  done:
  ClearErrors
FunctionEnd

; Microsoft documents both the machine and current-user EdgeUpdate keys.
Function DetectWebView
  StrCpy $WebReady 0
  SetRegView 32
  !insertmacro CheckEdge HKLM
  !insertmacro CheckEdge HKCU
  found:
  SetRegView 64
  ClearErrors
FunctionEnd

Function EnsureRuntimes
  check_vc:
    Call DetectVC
    StrCmp $VCReady 1 check_web
    IfSilent missing_vc
    MessageBox MB_YESNO|MB_ICONEXCLAMATION "缺少 Microsoft Visual C++ v14 x64 运行库。安装包未包含此组件。$\r$\n$\r$\n打开微软官方下载页？安装 x64 版本后，请返回这里重试。选择“否”将停止安装，原程序和数据保持不变。" IDNO missing_vc
    ExecShell "open" "https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist"
    MessageBox MB_RETRYCANCEL|MB_ICONINFORMATION "请在微软页面下载并安装 x64 版 VC++ 运行库，完成后点击“重试”。" IDRETRY check_vc
  missing_vc:
    SetErrorLevel 71
    Abort "未检测到 VC++ v14 x64 运行库。请从微软安装后重试。"
  check_web:
    Call DetectWebView
    StrCmp $WebReady 1 done
    DetailPrint "正在安装内置的 Microsoft Edge WebView2 运行库…"
    InitPluginsDir
    ClearErrors
    SetOutPath "$PLUGINSDIR"
    IfErrors failed
    File "MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
    IfErrors failed
    ExecWait '"$PLUGINSDIR\MicrosoftEdgeWebView2RuntimeInstallerX64.exe" /silent /install' $WebExit
    IfErrors failed
    Call DetectWebView
    StrCmp $WebReady 1 done
  failed:
    SetOutPath "$TEMP"
    !insertmacro Stop 72 "WebView2 安装未完成。请检查磁盘空间和系统安装策略，或从微软安装 WebView2 Evergreen x64 后重试。原程序和数据保持不变。"
  done:
    SetOutPath "$TEMP"
    ClearErrors
FunctionEnd

Var AppMutex
Var Registered
Var Highest
Var HistoryVersion
Var OldDisplay
Var OldName
Var OldInstall
Var OldSize
Var Stage
Var Saved
Var Placed
Var NewLink
Var DirtyKey
Var RestoreFailed
Var FreshDir
Var CreatedCore
Var CreatedNotices
Var Preserved

; Hold Tauri's single-instance mutex while swapping files. The independent
; installer mutex also excludes the signed in-app updater.
!macro ExcludeRunning
  System::Call 'kernel32::CreateMutexW(p 0,i 0,w "io.etorbit.desktop-sim")p.r1 ?e'
  Pop $2
  StrCpy $AppMutex $1
  ${If} $1 = 0
  ${OrIf} $2 = 183
    !insertmacro Stop 67 "请先断开连接，从系统托盘退出 EasyTier Orbit 后再试"
  ${EndIf}
!macroend

; Accept only canonical three-part decimal versions in the Windows PE range.
; Never pass malformed registry text to the permissive VersionCompare macro.
!macro VersionFunctions prefix
Function ${prefix}IncludeVersion
  StrCpy $1 0
  StrCpy $2 0
  StrCpy $3 ""
  digit:
    StrCpy $4 $0 1 $1
    IntOp $1 $1 + 1
    ${If} $4 == ""
    ${OrIf} $4 == "."
      StrCmp $3 "" invalid
      IntOp $5 $3 + 0
      StrCmp $5 $3 0 invalid
      ${If} $5 > 65535
        Goto invalid
      ${EndIf}
      IntOp $2 $2 + 1
      StrCpy $3 ""
      StrCmp $4 "" end_version digit
    ${EndIf}
    IntOp $5 $4 + 0
    StrCmp $4 $5 0 invalid
    StrCpy $3 "$3$4"
    StrLen $5 $3
    ${If} $5 > 5
      Goto invalid
    ${EndIf}
    Goto digit
  end_version:
    StrCmp $2 3 0 invalid
    ${VersionCompare} "$0" "$Highest" $5
    ${If} $5 == 1
      StrCpy $Highest $0
    ${EndIf}
    Return
  invalid:
    !insertmacro Stop 69 "无法核实已有版本。为保护用户数据，已停止操作"
FunctionEnd

Function ${prefix}ReadHighest
  StrCpy $Highest "0.0.0"
  ClearErrors
  ReadRegStr $HistoryVersion HKCU "${HISTORY}" "HighestVersion"
  ${IfNot} ${Errors}
    StrCpy $0 $HistoryVersion
    Call ${prefix}IncludeVersion
  ${EndIf}
  ${If} $Registered == 1
    ; DisplayVersion advances on in-app updates. InstallVersion belongs
    ; to the uninstaller and is absent on installations through v0.11.6.
    ReadRegStr $OldName HKCU "${KEY}" "DisplayName"
    ReadRegStr $OldDisplay HKCU "${KEY}" "DisplayVersion"
    StrCpy $0 $OldDisplay
    Call ${prefix}IncludeVersion
    ClearErrors
    ReadRegStr $OldInstall HKCU "${KEY}" "InstallVersion"
    ${IfNot} ${Errors}
      StrCpy $0 $OldInstall
      Call ${prefix}IncludeVersion
    ${EndIf}
    ReadRegDWORD $OldSize HKCU "${KEY}" "EstimatedSize"
    StrCpy $1 "$INSTDIR\${APP}"
    System::Call 'kernel32::GetFileAttributesW(w r1)i.r2'
    ${If} $2 != -1
      IntOp $2 $2 & 0x410
      ${If} $2 != 0
        !insertmacro Stop 62 "程序文件类型异常，已停止操作"
      ${EndIf}
      ; A missing or truncated executable is repairable from the recorded
      ; version. A readable PE may be newer than both registry values.
      ClearErrors
      GetDLLVersion "$INSTDIR\${APP}" $1 $2
      ${IfNot} ${Errors}
        IntOp $3 $1 >> 16
        IntOp $3 $3 & 0xffff
        IntOp $4 $1 & 0xffff
        IntOp $5 $2 >> 16
        IntOp $5 $5 & 0xffff
        StrCpy $0 "$3.$4.$5"
        Call ${prefix}IncludeVersion
      ${EndIf}
    ${EndIf}
  ${EndIf}
  ClearErrors
FunctionEnd
!macroend
!insertmacro VersionFunctions ""
!insertmacro VersionFunctions "un."

; Only rename the exact known files. core/, credentials, settings and
; unrelated files are never copied, overwritten, enumerated or removed.
!macro SaveOld file bit
  StrCpy $1 "$INSTDIR\${file}"
  System::Call 'kernel32::GetFileAttributesW(w r1)i.r2 ?e'
  Pop $3
  ${If} $2 != -1
    IntOp $2 $2 & 0x410
    ${If} $2 != 0
    ${OrIf} $Registered != 1
      Goto failed
    ${EndIf}
    ClearErrors
    Rename "$INSTDIR\${file}" "$Stage\previous\${file}"
    IfErrors failed
    IntOp $Saved $Saved | ${bit}
  ${ElseIf} $3 != 2
    Goto failed
  ${EndIf}
!macroend

!macro Publish file bit
  ClearErrors
  Rename "$Stage\${file}" "$INSTDIR\${file}"
  IfErrors failed
  IntOp $Placed $Placed | ${bit}
!macroend

!macro Restore file bit
  IntOp $0 $Placed & ${bit}
  ${If} $0 != 0
    ClearErrors
    Rename "$INSTDIR\${file}" "$Stage\${file}"
    ${If} ${Errors}
      StrCpy $RestoreFailed 1
    ${EndIf}
  ${EndIf}
  IntOp $0 $Saved & ${bit}
  ${If} $0 != 0
    ClearErrors
    Rename "$Stage\previous\${file}" "$INSTDIR\${file}"
    ${If} ${Errors}
      StrCpy $RestoreFailed 1
    ${EndIf}
  ${EndIf}
!macroend

!macro Clean file bit
  Delete "$Stage\${file}"
  Delete "$Stage\previous\${file}"
!macroend

!macro StageCleanup prefix
Function ${prefix}CleanStage
  SetOutPath "$TEMP"
  !include "Clean.nsh"
  RMDir "$Stage\previous\notices"
  RMDir "$Stage\previous\bundled-core"
  RMDir "$Stage\previous"
  RMDir "$Stage\notices"
  RMDir "$Stage\bundled-core"
  RMDir "$Stage"
FunctionEnd
!macroend
!insertmacro StageCleanup ""
!insertmacro StageCleanup "un."

; A private same-volume workspace is required. Never reuse an interrupted
; transaction, which may contain the only remaining original files.
!macro CreatePrivate path
  StrCpy $1 "${path}"
  System::Call 'kernel32::CreateDirectoryW(w r1,p 0)i.r2'
  ${If} $2 = 0
    Goto failed
  ${EndIf}
!macroend

!macro EnsureOwnedDirectory leaf flag
  StrCpy $1 "$INSTDIR\${leaf}"
  System::Call 'kernel32::CreateDirectoryW(w r1,p 0)i.r2'
  ${If} $2 != 0
    StrCpy ${flag} 1
  ${Else}
    System::Call 'kernel32::GetFileAttributesW(w r1)i.r2'
    IntOp $2 $2 & 0x410
    ${If} $2 != 16
      Goto failed
    ${EndIf}
  ${EndIf}
!macroend

!macro BeginStage
  StrCpy $Stage "$INSTDIR.${VERSION}.installing"
  StrCpy $1 "$Stage"
  System::Call 'kernel32::CreateDirectoryW(w r1,p 0)i.r2'
  ${If} $2 = 0
    !insertmacro Stop 63 "无法创建临时目录。请检查并备份 $Stage 后重试"
  ${EndIf}
  !insertmacro CreatePrivate "$Stage\previous"
  !insertmacro CreatePrivate "$Stage\previous\notices"
  !insertmacro CreatePrivate "$Stage\previous\bundled-core"
!macroend

Section "EasyTier Orbit"
  ; Ignore /D. Only an exact per-user Orbit registration can be serviced.
  StrCpy $INSTDIR "${BASE}"
  !insertmacro ExcludeRunning
  !insertmacro PlainDirectory "$LOCALAPPDATA"
  CreateDirectory "$LOCALAPPDATA\Programs"
  !insertmacro PlainDirectory "$LOCALAPPDATA\Programs"
  StrCpy $Registered 0
  ClearErrors
  ReadRegStr $0 HKCU "${KEY}" "InstallLocation"
  ${IfNot} ${Errors}
    StrCmp $0 "$INSTDIR" 0 occupied
    ReadRegStr $0 HKCU "${KEY}" "UninstallString"
    StrCmp $0 '$\"$INSTDIR\Uninstall.exe$\"' 0 occupied
    StrCpy $Registered 1
  ${Else}
    ; An incomplete registration must not be mistaken for a new install.
    ClearErrors
    EnumRegValue $0 HKCU "${KEY}" 0
    IfErrors +2
      Goto occupied
  ${EndIf}

  StrCpy $FreshDir 0
  StrCpy $Preserved 0
  StrCpy $1 "$INSTDIR"
  System::Call 'kernel32::GetFileAttributesW(w r1)i.r2 ?e'
  Pop $3
  ${If} $2 != -1
    !insertmacro PlainDirectory "$INSTDIR"
  ${ElseIf} $3 != 2
    Goto occupied
  ${EndIf}
  Call ReadHighest
  ${VersionCompare} "$Highest" "${VERSION}" $0
  ${If} $0 == 1
    !insertmacro Stop 68 "此设备已安装或曾使用 v$Highest，不能降级到 v${VERSION}。请使用 v$Highest 或更新的安装包"
  ${EndIf}

  ${If} $Registered == 1
    IfSilent confirmed
    ${If} $Highest == "${VERSION}"
      MessageBox MB_YESNO|MB_ICONQUESTION "重新安装 EasyTier Orbit v${VERSION}？$\r$\n$\r$\n将修复程序文件，保留服务器列表、用户设置、设备身份和自行导入的内核。" IDYES confirmed
    ${Else}
      MessageBox MB_YESNO|MB_ICONQUESTION "将 EasyTier Orbit 从 v$Highest 升级到 v${VERSION}？$\r$\n$\r$\n将保留服务器列表、用户设置、设备身份和自行导入的内核。" IDYES confirmed
    ${EndIf}
    SetErrorLevel 2
    Quit
  ${EndIf}
  confirmed:
  StrCpy $1 "$SMPROGRAMS\EasyTier Orbit.lnk"
  System::Call 'kernel32::GetFileAttributesW(w r1)i.r2 ?e'
  Pop $3
  StrCpy $NewLink 0
  ${If} $2 != -1
    IntOp $2 $2 & 0x410
    ${If} $Registered != 1
    ${OrIf} $2 != 0
      Goto occupied
    ${EndIf}
  ${ElseIf} $3 != 2
  ${AndIf} $3 != 3
    Goto occupied
  ${EndIf}
  StrCpy $1 "$INSTDIR"
  System::Call 'kernel32::CreateDirectoryW(w r1,p 0)i.r0'
  ${If} $0 != 0
    StrCpy $FreshDir 1
  ${Else}
    !insertmacro PlainDirectory "$INSTDIR"
    ${If} $Registered == 0
      ; Old uninstallers leave only core/. A marker and a matching user
      ; history also allow unrelated personal files left by this uninstaller.
      ${If} $HistoryVersion != ""
        IfFileExists "$INSTDIR\.orbit-preserved\." 0 scan_start
        !insertmacro PlainDirectory "$INSTDIR\.orbit-preserved"
        StrCpy $Preserved 1
      ${EndIf}
      scan_start:
      ClearErrors
      FindFirst $3 $4 "$INSTDIR\*"
      IfErrors occupied
      scan:
        StrCmp $4 "" accepted
        StrCmp $4 "." next
        StrCmp $4 ".." next
        StrCmp $4 "core" next
        StrCmp $Preserved 1 next
        FindClose $3
        Goto occupied
      next:
        FindNext $3 $4
        Goto scan
      accepted:
        FindClose $3
    ${EndIf}
    ${If} ${FileExists} "$INSTDIR\core"
      !insertmacro PlainDirectory "$INSTDIR\core"
    ${EndIf}
  ${EndIf}
  ; A real running executable cannot be opened for exclusive writes, even
  ; before its single-instance mutex is acquired.
  ${If} $Registered == 1
  ${AndIf} ${FileExists} "$INSTDIR\${APP}"
    StrCpy $1 "$INSTDIR\${APP}"
    System::Call 'kernel32::CreateFileW(w r1,i 0x40000000,i 0,p 0,i 3,i 0x00200000,p 0)p.r2'
    ${If} $2 = -1
      !insertmacro Stop 67 "程序文件正在使用或无法写入。请从托盘退出客户端后再试"
    ${EndIf}
    System::Call 'kernel32::CloseHandle(p r2)'
  ${EndIf}

  StrCpy $Saved 0
  StrCpy $Placed 0
  StrCpy $DirtyKey 0
  StrCpy $CreatedCore 0
  StrCpy $CreatedNotices 0
  ; Validate version, registration, existing paths and active process first.
  ; A rejected downgrade must never invoke a Microsoft installer.
  StrCpy $1 "$INSTDIR.${VERSION}.installing"
  System::Call 'kernel32::GetFileAttributesW(w r1)i.r2 ?e'
  Pop $3
  ${If} $2 != -1
  ${OrIf} $3 != 2
    Goto occupied
  ${EndIf}
  Call EnsureRuntimes
  !insertmacro BeginStage
  ClearErrors
  !include "files.nsh"
  WriteUninstaller "$INSTDIR.${VERSION}.installing\Uninstall.exe"
  IfErrors failed
  SetOutPath "$TEMP"
  !insertmacro EnsureOwnedDirectory "notices" $CreatedNotices
  !insertmacro EnsureOwnedDirectory "bundled-core" $CreatedCore
  !include "SaveOld.nsh"
  !include "Publish.nsh"
  IfFileExists "$SMPROGRAMS\EasyTier Orbit.lnk" registered_link
  SetOutPath "$INSTDIR"
  ClearErrors
  CreateShortcut "$SMPROGRAMS\EasyTier Orbit.lnk" "$INSTDIR\${APP}"
  IfErrors failed
  StrCpy $NewLink 1
  registered_link:
  StrCpy $DirtyKey 1
  ClearErrors
  ${If} $Registered == 0
    WriteRegStr HKCU "${KEY}" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\${APP}"
    WriteRegStr HKCU "${KEY}" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
    WriteRegStr HKCU "${KEY}" "QuietUninstallString" '$\"$INSTDIR\Uninstall.exe$\" /S'
    WriteRegDWORD HKCU "${KEY}" "NoModify" 1
    WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
  ${EndIf}
  WriteRegStr HKCU "${KEY}" "DisplayName" "EasyTier Orbit"
  WriteRegStr HKCU "${KEY}" "InstallVersion" "${VERSION}"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "${VERSION}"
  WriteRegDWORD HKCU "${KEY}" "EstimatedSize" ${KIB}
  IfErrors failed
  WriteRegStr HKCU "${HISTORY}" "HighestVersion" "${VERSION}"
  IfErrors failed
  ; Preserve the former bundled core on upgrade in exactly the format
  ; recognized and hash-checked by the application's fallback loader.
  ${If} $Registered == 1
  ${AndIf} $Highest != "${VERSION}"
    Call KeepPreviousCore
  ${EndIf}
  Call CleanStage
  SetErrorLevel 0
  Goto done

  occupied:
    !insertmacro Stop 63 "安装记录、目录或快捷方式与当前用户的 EasyTier Orbit 不匹配。请先检查并备份文件"
  failed:
    SetOutPath "$TEMP"
    StrCpy $RestoreFailed 0
    ${If} $DirtyKey == 1
      ClearErrors
      ${If} $Registered == 1
        ${If} $OldInstall == ""
          DeleteRegValue HKCU "${KEY}" "InstallVersion"
        ${Else}
          WriteRegStr HKCU "${KEY}" "InstallVersion" "$OldInstall"
        ${EndIf}
        ${If} $OldName == ""
          DeleteRegValue HKCU "${KEY}" "DisplayName"
        ${Else}
          WriteRegStr HKCU "${KEY}" "DisplayName" "$OldName"
        ${EndIf}
        WriteRegStr HKCU "${KEY}" "DisplayVersion" "$OldDisplay"
        WriteRegDWORD HKCU "${KEY}" "EstimatedSize" $OldSize
      ${Else}
        DeleteRegKey HKCU "${KEY}"
      ${EndIf}
      ${If} ${Errors}
        StrCpy $RestoreFailed 1
      ${EndIf}
    ${EndIf}
    ${If} $NewLink == 1
      Delete "$SMPROGRAMS\EasyTier Orbit.lnk"
    ${EndIf}
    !include "Restore.nsh"
    ${If} $RestoreFailed == 1
      !insertmacro Stop 70 "未能完整恢复程序，已保留备份。请勿删除 $Stage"
    ${EndIf}
    Call CleanStage
    ${If} $CreatedCore == 1
      RMDir "$INSTDIR\bundled-core"
    ${EndIf}
    ${If} $CreatedNotices == 1
      RMDir "$INSTDIR\notices"
    ${EndIf}
    ${If} $FreshDir == 1
      RMDir "$INSTDIR"
    ${EndIf}
    !insertmacro Stop 64 "安装未完成，已撤销更改。请检查文件占用、目录权限和磁盘空间"
  done:
SectionEnd

Function KeepPreviousCore
  IfFileExists "$Stage\previous\bundled-core\easytier-core.exe" 0 done
  IfFileExists "$Stage\previous\bundled-core\wintun.dll" 0 done
  System::Call 'ole32::CoCreateGuid(g .r0)i.r1'
  StrCmp $1 0 0 done
  ; {xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx} -> 24 lowercase hex digits.
  StrCpy $1 $0 8 1
  StrCpy $2 $0 4 10
  StrCpy $3 $0 12 25
  StrCpy $0 "$1$2$3"
  System::Call 'user32::CharLowerBuffW(w r0 r0,i 24)i.r1'
  StrCmp $1 24 0 done
  StrCpy $1 "$LOCALAPPDATA\Programs\.orbit-previous-$Highest-$0"
  System::Call 'kernel32::CreateDirectoryW(w r1,p 0)i.r2'
  StrCmp $2 0 done
  ClearErrors
  Rename "$Stage\previous\bundled-core" "$1\bundled-core"
  IfErrors 0 done
  RMDir "$1"
  done:
FunctionEnd

Section "Uninstall"
  StrCpy $INSTDIR "${BASE}"
  ReadRegStr $0 HKCU "${KEY}" "InstallLocation"
  ReadRegStr $1 HKCU "${KEY}" "InstallVersion"
  ${If} $0 != $INSTDIR
  ${OrIf} $1 != "${VERSION}"
    !insertmacro Stop 65 "安装记录与本版本不一致，已停止卸载"
  ${EndIf}
  !insertmacro PlainDirectory "$LOCALAPPDATA"
  !insertmacro PlainDirectory "$LOCALAPPDATA\Programs"
  !insertmacro PlainDirectory "$INSTDIR"
  !insertmacro PlainDirectory "$INSTDIR\notices"
  !insertmacro PlainDirectory "$INSTDIR\bundled-core"
  !insertmacro ExcludeRunning
  StrCpy $Registered 1
  Call un.ReadHighest
  ; Move the entire managed set before unregistering. If any file is in
  ; use, restore all earlier moves and keep a repairable registration.
  SetOutPath "$TEMP"
  StrCpy $Saved 0
  StrCpy $Placed 0
  !insertmacro BeginStage
  !include "SaveOld.nsh"
  ; In-app updates advance DisplayVersion without changing Uninstall.exe.
  ; Keep that version across uninstall. Old installers refuse a nonempty
  ; unregistered directory, so also leave an empty compatibility marker.
  CreateDirectory "$INSTDIR\.orbit-preserved"
  StrCpy $1 "$INSTDIR\.orbit-preserved"
  System::Call 'kernel32::GetFileAttributesW(w r1)i.r2'
  IntOp $2 $2 & 0x410
  ${If} $2 != 16
    Goto failed
  ${EndIf}
  ClearErrors
  WriteRegStr HKCU "${HISTORY}" "HighestVersion" "$Highest"
  IfErrors failed
  DeleteRegKey HKCU "${KEY}"
  IfErrors failed
  ReadRegStr $0 HKCU "${RUNKEY}" "EasyTierOrbit"
  ${If} $0 == '$\"$INSTDIR\${APP}$\" --orbit-autostart'
    DeleteRegValue HKCU "${RUNKEY}" "EasyTierOrbit"
  ${EndIf}
  Delete "$SMPROGRAMS\EasyTier Orbit.lnk"
  Call un.CleanStage
  RMDir "$INSTDIR\notices"
  RMDir "$INSTDIR\bundled-core"
  SetErrorLevel 0
  Goto done
  failed:
    StrCpy $RestoreFailed 0
    !include "Restore.nsh"
    ${If} $RestoreFailed == 1
      !insertmacro Stop 70 "未能完整恢复程序，已保留备份。请勿删除 $Stage"
    ${EndIf}
    Call un.CleanStage
    !insertmacro Stop 64 "卸载未完成，已恢复程序文件。请关闭占用文件的应用后再试"
  done:
SectionEnd
