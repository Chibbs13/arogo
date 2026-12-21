"""Trusted bootstrap copied into an isolated Python command, never imported by agents.

The result is untrusted data: the host validates its size, shape and planned paths.
The child has only capped tmpfs writes; exports travel over a bounded pipe.
"""

RUNNER = r"""
import base64,json,os,shutil,stat,subprocess,sys
shutil.copytree('/input','/work',dirs_exist_ok=True)
kind,program,planned=sys.argv[1],sys.argv[2],json.loads(sys.argv[3])
command=['/usr/bin/python3','-S','-c',program] if kind=='python' else ['/usr/bin/sh','-c',program]
child=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,cwd='/work')
output=child.stdout.read(65537)
if len(output)>65536:
    os._exit(78)
code=child.wait()
artifacts={}
if code==0:
    for path in planned:
        descriptors=[]
        try:
            parent=os.open('/work',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            descriptors.append(parent)
            names=path.split('/')
            for name in names[:-1]:
                parent=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
                descriptors.append(parent)
            fd=os.open(names[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
            descriptors.append(fd)
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
                raise ValueError('Artifact is not an ordinary isolated file')
            data=os.read(fd,262145)
            if len(data)>262144:
                raise ValueError('Artifact exceeds 256 KiB')
            artifacts[path]=base64.b64encode(data).decode('ascii')
        finally:
            for fd in reversed(descriptors): os.close(fd)
print(json.dumps({'return_code':code,'output':output.decode('utf-8','replace'),'artifacts':artifacts}))
"""
