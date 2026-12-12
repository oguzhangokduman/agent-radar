' Konsol penceresi acmadan baslatir: cift tikla veya Baslangic klasorune kisayol koy.
Set sh = CreateObject("WScript.Shell")
root = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = root
sh.Run """" & root & "\.venv\Scripts\pythonw.exe"" -E """ & root & "\run_radar.pyw""", 0, False
