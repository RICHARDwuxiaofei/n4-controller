Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = dir & "\.venv\Scripts\pythonw.exe"
gui = dir & "\gui.pyw"
If Not fso.FileExists(pyw) Then
    MsgBox "Missing .venv\Scripts\pythonw.exe", 16, "MBox-N4"
    WScript.Quit 1
End If
shell.CurrentDirectory = dir
shell.Run Chr(34) & pyw & Chr(34) & " " & Chr(34) & gui & Chr(34), 0, False
