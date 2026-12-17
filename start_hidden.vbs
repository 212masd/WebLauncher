' WebLauncher - start server hidden (no console window)
' Used by the autostart installer. Pure ASCII source.
' Uses the project virtualenv if present, falls back to pyw.exe.
Set fso = CreateObject("Scripting.FileSystemObject")
Set ws = CreateObject("Wscript.Shell")
ws.CurrentDirectory = "D:\WebLauncher"
pyw = "D:\WebLauncher\.venv\Scripts\pythonw.exe"
If Not fso.FileExists(pyw) Then
    home = ws.ExpandEnvironmentStrings("%USERPROFILE%")
    pyw = home & "\AppData\Local\Programs\Python\Python315\pythonw.exe"
    If Not fso.FileExists(pyw) Then pyw = "pyw.exe"
End If
ws.Run """" & pyw & """ """ & "D:\WebLauncher\run.py" & """", 0, False
