"""Trusted bootstrap copied into an isolated Python command, never imported by agents.

After a successful program it reports every ordinary file created or changed under
/work compared with the read-only /input copy. The result is untrusted data: the host
validates its size, shape and paths before publishing anything to the workspace.
The child has only capped tmpfs writes; exports travel over a bounded pipe.
"""

MAX_CHANGED = 100
MAX_CHANGED_BYTES = 2 * 1024 * 1024
SKIPPED_DIRECTORIES = ("__pycache__", ".pytest_cache")  # Caches, not project files.

RUNNER = r"""
import base64,json,os,shutil,stat,subprocess,sys
shutil.copytree('/input','/work',dirs_exist_ok=True)
kind,program,limits=sys.argv[1],sys.argv[2],json.loads(sys.argv[3])
command=['/usr/bin/python3','-S','-c',program] if kind=='python' else ['/usr/bin/sh','-c',program]
environment=dict(os.environ,PYTHONDONTWRITEBYTECODE='1')
child=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,cwd='/work',env=environment)
output=child.stdout.read(65537)
if len(output)>65536:
    os._exit(78)
code=child.wait()
changed,skipped,seen,problem,total={},[],set(),None,0
def walk(relative):
    global problem,total
    with os.scandir('/work/'+relative if relative else '/work') as entries:
        for entry in sorted(entries,key=lambda e:e.name):
            path=relative+'/'+entry.name if relative else entry.name
            if entry.is_dir(follow_symlinks=False):
                if entry.name not in limits['skip']:
                    walk(path)
                continue
            if not entry.is_file(follow_symlinks=False):
                skipped.append(path+': not a regular file')
                continue
            seen.add(path)
            fd=os.open('/work/'+path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            try:
                info=os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
                    skipped.append(path+': not an ordinary file')
                    continue
                data=os.read(fd,limits['file']+1)
            finally:
                os.close(fd)
            try:
                with open('/input/'+path,'rb') as original:
                    if original.read(limits['file']+1)==data:
                        continue
            except OSError:
                pass
            if len(data)>limits['file']:
                problem=path+' exceeds 256 KiB'
            total+=len(data)
            changed[path]=base64.b64encode(data).decode('ascii')
if code==0:
    walk('')
    for top,_,files in os.walk('/input'):
        for name in files:
            path=os.path.relpath(os.path.join(top,name),'/input')
            if path not in seen and not set(path.split('/'))&set(limits['skip']):
                skipped.append(path+': deleted in isolation; kept in the workspace')
    if len(changed)>limits['count'] or total>limits['bytes']:
        problem='more than %d changed files or %d bytes'%(limits['count'],limits['bytes'])
    if problem:
        changed={}
print(json.dumps({'return_code':code,'output':output.decode('utf-8','replace'),'changed':changed,'skipped':skipped[:20],'problem':problem}))
"""
