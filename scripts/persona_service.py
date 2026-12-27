"""Manual launcher for a provisioned loopback-only Persona v0.26.0 profile.

No package installation, pairing, account creation or automatic startup.
Windows operator may request 'start'; stop is local CLI only.
"""
from contextlib import contextmanager
import ctypes
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request

HUB = ("/usr/local/bin/personad", "hub", "run")
NODE = ("/usr/local/bin/node", "/opt/lanya/scripts/persona_runtime.mjs")
HOME = "~"
HUB_URL = "http://127.0.0.1:18660/"
PG = "/var/lib/postgresql"
CHECK = r"""
import json,os,stat,sys,urllib.parse as url
from pathlib import Path
def check(value):
    if not value:
        sys.exit(2)
base=Path('.persona')
p=base/'hub.json'
for target in (base,base/'log',p):
    s=target.lstat()
    check((stat.S_ISREG if target==p else stat.S_ISDIR)(s.st_mode))
    check(s.st_uid==os.getuid() and not s.st_mode&0o077)
check(not Path('/mnt/c/Windows').exists() and not Path('/mnt/e').exists())
check((base/'bin/personad').resolve()==Path('/usr/local/bin/personad'))
j=json.loads(p.read_bytes())
check(j['listen']=='127.0.0.1:18660' and j['public_url']=='http://127.0.0.1:18660')
check(j['public'].get('tls_listen') in ('','127.0.0.1:18662'))
check(not j['public'].get('advertise_ipv6') and not j['public'].get('advertise_lan'))
check(j['security']['private_network_only'] and j['security']['plaintext_loopback_only'])
check(j['admin']['access']=='loopback' and j['admin']['first_setup']=='code')
check(not j['auto_update_nodes'] and all(m.get('kind')=='local' for m in j['machines']))
db=url.urlsplit(j['database_url'])
check(db.scheme=='postgres' and db.hostname is None and db.path=='/persona')
check(url.parse_qs(db.query).get('host')==['/var/lib/postgresql/socket'])
"""
VERIFY = r"""
import hashlib,sys
from pathlib import Path
def digest(p):
    if p.resolve()!=p or p.stat().st_uid!=0 or not p.is_file():
        sys.exit(2)
    with p.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()
sdk=Path('/opt/lanya/integrations/runtime-sdk')
listing=''.join(digest(p)+'  ./'+p.relative_to(sdk).as_posix()+'\n' for p in sorted(sdk.rglob('*'),key=str) if p.is_file())
for actual,expected in (
    (digest(Path('/usr/local/bin/personad')),'d54e5a4708290261d3f97d590a910579afe4d095892dec1b34c957be03c2c780'),
    (digest(Path('/usr/local/bin/node')),'e237a2839d0cbdc9a9a2adda1a184afc0f5b20306ffbe923af5686550472d8a8'),
    (digest(Path('/opt/lanya/scripts/persona_runtime.mjs')),sys.argv[1]),
    (hashlib.sha256(listing.encode()).hexdigest(),'ae473da6504e5e84362d8537145d3d9fdbc734b88b057c65d31c3f946fca18a7')):
    if actual!=expected:
        sys.exit(2)
"""
PROCESS = r"""
import os,signal,sys
from pathlib import Path
action,pidfile,log,*cmd=sys.argv[1:]
target=Path('.persona')/pidfile
if action=='launch':
    os.umask(0o077)
    fd=os.open('.persona/log/'+log,os.O_CREAT|os.O_WRONLY|os.O_APPEND|os.O_NOFOLLOW,0o600)
    os.dup2(fd,1)
    os.dup2(fd,2)
    tmp=target.with_name('.'+os.urandom(16).hex())
    with tmp.open('xb') as f:
        f.write(str(os.getpid()).encode())
    os.replace(tmp,target)
    os.environ['LANG']='C.UTF-8'
    os.execv(cmd[0],cmd)
if not target.exists():
    sys.exit(3)
pid=int(target.read_text().strip())
if pid<=1:
    sys.exit(2)
folder=Path('/proc')/str(pid)
if not folder.exists() or folder.stat().st_uid!=os.getuid():
    sys.exit(3)
if (folder/'cmdline').read_bytes().rstrip(b'\0').split(b'\0')!=[s.encode() for s in cmd]:
    sys.exit(3)
if action=='stop':
    os.kill(pid,signal.SIGTERM)
"""


def args(user, *cmd):
    return [str(Path(os.environ["SystemRoot"]) / "System32" / "wsl.exe"), "--distribution", "Lanya-Persona",
            "--user", user, "--cd", HOME if user == "lanya" else "/", "--exec", *cmd]


def run(*cmd, user="lanya", timeout=20, check=True):
    return subprocess.run(args(user, *cmd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=timeout, check=check,
                          creationflags=subprocess.CREATE_NO_WINDOW)


def process(hub, action):
    tail = ("hub.launch.pid", "local.log", *HUB) if hub else ("local-viewer.pid", "viewer.log", *NODE, "serve")
    return ("/usr/bin/python3", "-I", "-c", PROCESS, action, *tail)


def active(hub, stop=False):
    rc = run(*process(hub, "stop" if stop else "check"), check=False).returncode
    if rc not in (0, 3):
        raise RuntimeError()
    return rc == 0


def connected():
    result = run(*NODE, "status", timeout=8, check=False)
    return result.returncode == 0 and json.loads(result.stdout) == {"online": True}


class LoopbackOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def ready():
    if not active(True):
        return False
    try:
        local = urllib.request.build_opener(urllib.request.ProxyHandler({}), LoopbackOnly())
        with local.open(HUB_URL + "admin/", timeout=2) as page:
            return (page.status == 200 and b"<title>Persona " in page.read(65536)
                    and run("/usr/bin/test", "-S", ".persona/runtime.sock", check=False).returncode == 0)
    except OSError:
        return False


def wait_for(test):
    end = time.monotonic() + 30
    while time.monotonic() < end:
        if test():
            return
        time.sleep(.4)
    raise TimeoutError()


def launch(hub):
    if active(hub):
        return
    if hub:
        for port in (18660, 18662):
            with socket.socket() as s:
                s.settimeout(.35)
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    raise RuntimeError()
    child = subprocess.Popen(args("lanya", "/usr/bin/setsid", "--fork", "--wait", *process(hub, "launch")),
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW)
    time.sleep(.45)
    if child.poll() is not None:
        raise RuntimeError()


def postgres(command):
    return run("/usr/lib/postgresql/17/bin/pg_ctl", "-D", PG+"/lanya", "-l", PG+"/lanya.log", "-w", command,
               user="postgres", timeout=70, check=command != "status").returncode == 0


@contextmanager
def exclusive():
    # The panel has two server processes. Never launch the same instance twice.
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateMutexW.restype = ctypes.c_void_p
    guard = api.CreateMutexW(None, False, r"Local\LanyaPersonaOperator")
    if not guard:
        raise OSError()
    try:
        if ctypes.get_last_error() == 183:
            raise RuntimeError()
        yield
    finally:
        api.CloseHandle(ctypes.c_void_p(guard))


def main(command):
    if os.name != "nt" or command not in ("start", "status", "stop"):
        raise ValueError()
    with exclusive():
        run("/usr/bin/python3", "-I", "-c", CHECK, timeout=45)
        if command == "stop":
            for hub in (False, True):
                if active(hub, stop=True):
                    wait_for(lambda: not active(hub))
            if postgres("status"):
                postgres("stop")
            return
        if command == "start":
            source = Path(__file__).with_name("persona_runtime.mjs").read_bytes().replace(b"\r\n", b"\n")
            run("/usr/bin/python3", "-I", "-c", VERIFY, hashlib.sha256(source).hexdigest())
            if not postgres("status"):
                postgres("start")
            launch(True)
            wait_for(ready)
            launch(False)
            wait_for(connected)
        if not ready() or not active(False) or not connected():
            raise RuntimeError()


if __name__ == "__main__":
    try:
        operation, = sys.argv[1:]
        main(operation)
    except Exception:
        print("未确认本机 Persona 就绪，请检查专用 WSL 实例、版本和本地端口。")
        sys.exit(1)
    print("本机 Persona 已停止。" if operation == "stop" else "本机 Persona 和 Lanya 节点已连接。")
