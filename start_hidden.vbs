' WebLauncher - start server hidden (no console window)
' Pure ASCII source. Portable: derives project root from this script's location.
Set fso = CreateObject("Scripting.FileSystemObject")
Set ws = CreateObject("Wscript.Shell")
root = fso.GetParentFolderName(ws.ScriptFullName)
ws.CurrentDirectory = root
pyw = root & "\.venv\Scripts\pythonw.exe"
If Not fso.FileExists(pyw) Then pyw = "pyw.exe"
ws.Run """" & pyw & """ """ & root & "\run.py""", 0, False
