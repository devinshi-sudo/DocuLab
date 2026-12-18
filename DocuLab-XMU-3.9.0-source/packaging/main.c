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
