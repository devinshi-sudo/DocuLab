$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.IO.Compression.FileSystem
$title='史师傅厨房-厦大专用版'
$base=Join-Path $env:LOCALAPPDATA 'Programs'
$dest=Join-Path $base 'DocuLab-XMU'
$tmp=Join-Path $base ([guid]::NewGuid().ToString())
try {
 if(Test-Path -LiteralPath $dest){throw '安装目录已存在。请先关闭程序，将原程序文件夹改名备份后再安装。'}
 if([Windows.Forms.MessageBox]::Show(('安装到 '+$dest+[Environment]::NewLine+'将创建桌面和开始菜单快捷方式。请预留至少 3 GB 空间。'),$title,'OKCancel','Information') -ne 'OK'){exit 0}
 Write-Host '正在安装程序并校验 OCR 模型，请稍候…'
 [IO.Compression.ZipFile]::ExtractToDirectory($env:XMU_SETUP_PATH,$tmp)
 $src=Join-Path $tmp 'DocuLab-XMU'
 $manifest=Get-Content -LiteralPath (Join-Path $src 'release.json') -Encoding UTF8 -Raw | ConvertFrom-Json
 foreach($p in $manifest.psobject.Properties){
 if((Get-FileHash -LiteralPath (Join-Path $src $p.Name) -Algorithm SHA256).Hash -ne $p.Value){throw ('校验失败 '+$p.Name)}
 }
 [IO.Directory]::Move($src,$dest)
 $shell=New-Object -ComObject WScript.Shell
 foreach($folder in @('Desktop','Programs')){
 $link=$shell.CreateShortcut((Join-Path ($shell.SpecialFolders.Item($folder)) ($title+'.lnk')))
 $link.TargetPath=Join-Path $dest '启动_厦大专用版.bat'
 $link.WorkingDirectory=$dest
 $link.IconLocation=(Join-Path $dest 'runtime\python.exe')+',0'
 $link.Save()
 }
 [void][Windows.Forms.MessageBox]::Show('安装完成。双击桌面快捷方式启动。首次使用本机 OCR 时请保持联网。',$title)
} catch {
 [void][Windows.Forms.MessageBox]::Show(($_.Exception.Message+[Environment]::NewLine+$dest),$title,'OK','Error')
 exit 1
} finally {
 if(Test-Path -LiteralPath $tmp){Remove-Item -LiteralPath $tmp -Recurse -Force}
}
