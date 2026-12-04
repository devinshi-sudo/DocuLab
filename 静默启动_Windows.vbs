Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = baseDir

' Prefer pythonw / pyw so no black console window stays open on Windows
On Error Resume Next
rc = shell.Run("pyw -3 """ & baseDir & "\DocuLab.py""", 0, False)
If Err.Number <> 0 Then
  Err.Clear
  rc = shell.Run("pythonw """ & baseDir & "\DocuLab.py""", 0, False)
  If Err.Number <> 0 Then
    Err.Clear
    shell.Run "cmd /c """ & baseDir & "\启动_Windows.bat""", 1, False
  End If
End If
