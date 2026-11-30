#define _GNU_SOURCE
#include <signal.h>
#include <sys/prctl.h>
#include <sys/types.h>
#include <unistd.h>

/* Keep a computation from surviving abrupt death of its direct controller. */
int main(int argc,char **argv)
{
    if(argc<2)return 125;
    pid_t parent=getppid();
    if(parent==1 || prctl(PR_SET_PDEATHSIG,SIGKILL)!=0 || getppid()!=parent)return 125;
    execvp(argv[1],argv+1);
    return 127;
}
