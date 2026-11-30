Option Explicit
' 伴译后台启动脚本。不写死任何机器专属路径。
' 优先级：python.local.txt（可选，本机覆盖，已 gitignore） > PATH 中的 pythonw.exe
' 如果 Python 是便携版 / 不在 PATH，请在脚本同目录新建 python.local.txt，
' 内容只写一行 pythonw.exe 的绝对路径即可。
Dim fso, ws, dir, script, pyw, overrideFile, ts, line

Set fso = CreateObject("Scripting.FileSystemObject")
Set ws  = CreateObject("WScript.Shell")
dir     = fso.GetParentFolderName(WScript.ScriptFullName)
script  = dir & "\banyi_local.py"
pyw     = "pythonw.exe"

overrideFile = dir & "\python.local.txt"
If fso.FileExists(overrideFile) Then
    Set ts = fso.OpenTextFile(overrideFile, 1)
    If Not ts.AtEndOfStream Then
        line = Trim(ts.ReadLine())
        If line <> "" Then pyw = line
    End If
    ts.Close
End If

ws.Run """" & pyw & """ """ & script & """", 0, False
