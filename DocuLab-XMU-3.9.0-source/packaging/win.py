import struct as s,subprocess,zipfile,pathlib,json,hashlib
P=pathlib.Path
d='史师傅厨房-厦大专用版'
src=P(d+'-Windows')
out=P('安装包')/(d+'_Windows-x64-Setup.exe')
apis='GetModuleFileNameW SetEnvironmentVariableW GetSystemDirectoryW lstrcatW CreateProcessW WaitForSingleObject GetExitCodeProcess ExitProcess'.split()
cmd='powershell.exe -NoProfile -STA -Command "'+'\r\n'.join(P('packaging/setup.ps1').read_text().splitlines())+'"'
def wide(x):return '.byte '+','.join(map(str,(x+'\0').encode('utf-16le')))+'\n'
asm=r'''
.text
start:
subq $248,%rsp
xorl %ecx,%ecx
leaq buf(%rip),%rdx
movl $32768,%r8d
callq *iat(%rip)
testl %eax,%eax
jz fail
leaq key(%rip),%rcx
leaq buf(%rip),%rdx
callq *iat+8(%rip)
testl %eax,%eax
jz fail
leaq buf(%rip),%rcx
movl $32768,%edx
callq *iat+16(%rip)
testl %eax,%eax
jz fail
leaq buf(%rip),%rcx
leaq suffix(%rip),%rdx
callq *iat+24(%rip)
leaq 32(%rsp),%rdi
xorl %eax,%eax
movl $26,%ecx
rep stosq
leaq 80(%rsp),%rax
movl $104,(%rax)
movq %rax,64(%rsp)
leaq 192(%rsp),%rax
movq %rax,72(%rsp)
leaq buf(%rip),%rcx
leaq cmd(%rip),%rdx
xorl %r8d,%r8d
xorl %r9d,%r9d
callq *iat+32(%rip)
testl %eax,%eax
jz fail
movq 192(%rsp),%rcx
movl $-1,%edx
callq *iat+40(%rip)
movq 192(%rsp),%rcx
leaq 224(%rsp),%rdx
callq *iat+48(%rip)
movl 224(%rsp),%ecx
jmp quit
fail:
movl $1,%ecx
quit:
callq *iat+56(%rip)
.org 4096
imports:
.long lookup-start+4096,0,0,dll-start+4096,iat-start+4096
.zero 20
dll:
.asciz "KERNEL32.dll"
.balign 8
'''
for label in ['lookup','iat']:
 asm+=label+':\n'+''.join(f'.long fn{i}-start+4096,0\n' for i in range(len(apis)))+'.quad 0\n'
for i,name in enumerate(apis):asm+=f'.balign 2\nfn{i}:\n.short 0\n.asciz "{name}"\n'
asm+='key:\n'+wide('XMU_SETUP_PATH')+'suffix:\n'+wide(r'\WindowsPowerShell\v1.0\powershell.exe')+'cmd:\n'+wide(cmd)+'.balign 512\nbuf:\n'
P('packaging/setup.s').write_text(asm)
subprocess.run(['clang','-target','x86_64-pc-windows-msvc','-c','packaging/setup.s','-o','packaging/setup.obj'],check=True)
obj=P('packaging/setup.obj').read_bytes()
n,off,rel=s.unpack_from('<III',obj,36)
assert not rel
code=obj[off:off+n]
h=bytearray(512)
def put(pos,fmt,*vals):s.pack_into('<'+fmt,h,pos,*vals)
put(0,'2s',b'MZ')
put(60,'I',128)
put(128,'4sHHIIIHH',b'PE',0x8664,2,0,0,0,240,0x23)
put(152,'HBBIIIIIQIIHHHHHHIIIIHHQQQQII',523,14,0,4096,n-4096,0,4096,4096,0x140000000,4096,512,6,0,1,0,6,0,0,(n+4096+65536+4095)&~4095,512,0,3,0x8100,1048576,4096,1048576,4096,0,16)
put(272,'II',8192,40)
put(392,'8sIIIIIIII',b'.text',4096,4096,4096,512,0,0,0,0x60000020)
put(432,'8sIIIIIIII',b'.data',n-4096+65536,8192,n-4096,4608,0,0,0,0xc0000040)
out.write_bytes(h+code)
manifest=json.loads((src/'release.json').read_text())
with zipfile.ZipFile(out,'a',allowZip64=True) as z:
 for f in [*manifest,'release.json']:
  z.write(src/f,'DocuLab-XMU/'+f)
 z.write(next(P('.').glob('史*html')),'DocuLab-XMU/使用说明.html')
with zipfile.ZipFile(out) as z:
 for f,digest in manifest.items():
  with z.open('DocuLab-XMU/'+f) as r:
   sha=hashlib.sha256()
   for b in iter(lambda:r.read(1024*1024),b''):sha.update(b)
   assert sha.hexdigest()==digest,f
 print(len(manifest),out.stat().st_size)
