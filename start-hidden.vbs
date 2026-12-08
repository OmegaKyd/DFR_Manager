Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
folder = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = folder
pythonw = "pythonw"
If shell.Run("where pythonw", 0, True) <> 0 Then
  pythonw = "pyw -3"
End If
' start.bat has already checked the packages; when this file is opened directly, check them here.
If shell.Environment("PROCESS")("DFR_REQS_CHECKED") <> "1" Then
  If shell.Run(pythonw & " check_requirements.py", 0, True) <> 0 Then
    MsgBox "DFR Manager is missing Python packages and could not install them." & vbCrLf & _
      "Connect to the internet and start it again, or run start-console.bat to see why." & vbCrLf & _
      "Details: start.log in " & shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\DFR Manager", vbExclamation, "DFR Manager 1.0.34"
    WScript.Quit 1
  End If
End If
shell.Run pythonw & " server.py", 0, False
