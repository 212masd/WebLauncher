' LanSoftCenter - start server hidden (no console window)
' Used by the autostart installer. Pure ASCII source.
Set ws = CreateObject("Wscript.Shell")
home = ws.ExpandEnvironmentStrings("%USERPROFILE%")
pyw = home & "\AppData\Local\Programs\Python\Python315\pythonw.exe"
If Not CreateObject("Scripting.FileSystemObject").FileExists(pyw) Then
    pyw = "pyw.exe"
End If
ws.CurrentDirectory = "D:\WebLauncher"
ws.Run """" & pyw & """ ""D:\WebLauncher\server.py""", 0, False
