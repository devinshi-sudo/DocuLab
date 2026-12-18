set -eu
d="史师傅厨房-厦大专用版"
a="packaging/root/$d.app/Contents"
mkdir -p "$a/MacOS" "$a/Resources"
cat > packaging/main.c <<'C'
#include <mach-o/dyld.h>
#include <unistd.h>
#include <libgen.h>
#include <stdio.h>
int main(void){
 char path[4096],cmd[8192]; uint32_t size=sizeof(path);
 if(_NSGetExecutablePath(path,&size))return 1;
 snprintf(cmd,sizeof(cmd),"%s/../Resources/史师傅厨房-厦大专用版/启动_厦大专用版.command",dirname(path));
 return execl("/usr/bin/open","open","-a","Terminal",cmd,NULL);
}
C
clang -arch arm64 -mmacosx-version-min=14.0 packaging/main.c -o "$a/MacOS/Launcher"
python3 - "$a" "$d" <<'PY'
import plistlib,sys,glob,zipfile,pathlib,os
a,d=sys.argv[1:]
plistlib.dump(dict(CFBundleExecutable='Launcher',CFBundleIdentifier='cn.historytools.doculab.xmu',CFBundleName=d,CFBundlePackageType='APPL',CFBundleShortVersionString='3.9.0',CFBundleVersion='20261217',LSMinimumSystemVersion='14.0'),open(a+'/Info.plist','wb'))
with zipfile.ZipFile(glob.glob(d+'-Mac/分享包/*.zip')[0]) as z:
 for f in z.infolist():
  assert f.filename.startswith(d+'/')
  p=z.extract(f,a+'/Resources')
  os.chmod(p,0o755 if f.external_attr>>16&73 else 0o644)
PY
cp 史*html "$a/Resources/$d/"
test -x "$a/Resources/$d/启动_厦大专用版.command"
codesign --force --sign - --timestamp=none "packaging/root/$d.app"
out="安装包/${d}_macOS-arm64_App.zip"
python3 - "$out" <<'PY'
from pathlib import Path
from zipfile import ZipFile,ZIP_STORED,ZIP_DEFLATED
import sys
base=Path('packaging/root')
with ZipFile(sys.argv[1],'w') as z:
 for p in base.rglob('*'):
  if p.is_file():
   z.write(p,p.relative_to(base),ZIP_STORED if p.suffix=='.safetensors' else ZIP_DEFLATED,compresslevel=1)
PY
ditto -x -k "$out" packaging/checkzip
app="packaging/checkzip/$d.app"
codesign --verify --verbose=2 "$app"
plutil -lint "$app/Contents/Info.plist"
r="$app/Contents/Resources/$d"
cmp "$r/models/MiniCPM-OCR-1.0/model.safetensors" "${d}-Mac/models/MiniCPM-OCR-1.0/model.safetensors"
"$r/启动_厦大专用版.command" --help
"$r/runtime/bin/python3" -IB -c 'import torch,transformers;print(torch.__version__,transformers.__version__)'
(cd 安装包; grep -v '_App.zip' SHA256.txt > .hashes; shasum -a 256 *_App.zip >> .hashes; mv .hashes SHA256.txt; ls -lh *zip)
