"""Official Linux Chrome installed as a project component, never as host fallback."""
import hashlib, json, os, platform, re, shutil, subprocess, tempfile, threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from .browser_provider_registry import provider_root, runtime_data_root

PROVIDER = "google-chrome-linux"
SOURCE = "https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb"
_LOCK = threading.Lock()
_PROCESS = None
_PROFILE_GUARD = None

def install():
    if platform.system() != "Linux" or platform.machine().lower() not in {"x86_64", "amd64"}:
        return {"success": False, "error": "google_chrome_requires_linux_amd64"}
    if not shutil.which("dpkg-deb"):
        return {"success": False, "error": "dpkg_deb_required"}
    with _LOCK, tempfile.TemporaryDirectory(prefix="prism-google-chrome-") as tmp:
        package = Path(tmp)/"chrome.deb"
        digest = hashlib.sha256(); size = 0
        with urlopen(Request(SOURCE, headers={"User-Agent":"Prism-browser-manager"}), timeout=120) as response, package.open("wb") as output:
            u = urlsplit(response.geturl())
            if u.scheme != "https" or u.hostname != "dl.google.com":
                raise ValueError("untrusted_chrome_download")
            while chunk := response.read(1024*1024):
                size += len(chunk)
                if size > 500*1024*1024:
                    raise ValueError("chrome_package_too_large")
                digest.update(chunk); output.write(chunk)
        def field(name):
            return subprocess.check_output(["dpkg-deb","-f",str(package),name],text=True).strip()
        version=field("Version")
        if field("Package") != "google-chrome-stable" or field("Architecture") != "amd64" or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){3}(?:-[0-9]+)?",version):
            raise ValueError("invalid_google_chrome_package")
        versions=provider_root(PROVIDER)/"versions";versions.mkdir(parents=True,exist_ok=True)
        destination=versions/version
        if destination.exists():
            if not (destination/'opt/google/chrome/chrome').is_file() or not (destination/'manifest.json').is_file():
                raise ValueError("incomplete_chrome_installation")
            return {"success":True,"output":"already installed "+version}
        with tempfile.TemporaryDirectory(prefix="chrome-",suffix=".staging",dir=versions) as stage:
            staged=Path(stage)
            # Extract package payload only: no root installation or maintainer scripts.
            subprocess.run(["dpkg-deb","-x",str(package),str(staged)],check=True,capture_output=True,timeout=120)
            executable=staged/'opt/google/chrome/chrome'
            if not executable.is_file() or not executable.resolve().is_relative_to(staged.resolve()):
                raise ValueError("chrome_binary_missing")
            observed=subprocess.check_output([str(executable),"--version"],text=True,timeout=10).strip()
            if not observed.startswith("Google Chrome "):
                raise ValueError("not_google_chrome")
            manifest={"provider":PROVIDER,"version":version,"source":SOURCE,"sha256":digest.hexdigest(),"provenance":"Google HTTPS package; digest recorded locally, not a signature verification", "installedAt":datetime.now(timezone.utc).isoformat(),"executableRelativePath":"opt/google/chrome/chrome","binaryVersion":observed}
            (staged/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
            staged.rename(destination)
        current=provider_root(PROVIDER)/'current.json';tmpfile=current.with_suffix('.tmp')
        tmpfile.write_text(json.dumps({"version":version}),encoding='utf-8');os.replace(tmpfile,current)
        return {"success":True,"output":observed+" installed; platform preferences unchanged"}

def launch():
    global _PROCESS, _PROFILE_GUARD
    if platform.system() != 'Linux' or not os.getenv('DISPLAY'):
        return {"success":False,"error":"linux_desktop_required"}
    from .project_browsers import installed_browsers
    candidates=[x for x in installed_browsers() if x['provider']==PROVIDER]
    if not candidates:
        return {"success":False,"error":"google_chrome_not_installed"}
    with _LOCK:
        if _PROCESS is not None and _PROCESS.poll() is None:
            return {"success":True,"running":True}
        profile=runtime_data_root()/'devtools/google-chrome-profile';profile.mkdir(parents=True,exist_ok=True)
        import fcntl,socket,time
        if _PROFILE_GUARD is None:
            guard=(profile/'.prism-component.lock').open('a')
            try:fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                guard.close();return {"success":False,"error":"chrome_profile_in_use"}
            _PROFILE_GUARD=guard
        lock=profile/'SingletonLock';owner=profile/'.prism-owner.json'
        if lock.is_symlink():
            target=os.readlink(lock)
            try:
                previous=json.loads(owner.read_text(encoding='utf-8'))
                host,pid=target.rsplit('-',1)
                alive=host==socket.gethostname() and Path('/proc',pid).exists()
                managed=previous.get('host')==host and previous.get('profile')==str(profile)
            except (OSError,ValueError):alive=True;managed=False
            if managed and not alive:
                stamp=str(time.time_ns())
                for name in ('SingletonLock','SingletonSocket','SingletonCookie'):
                    link=profile/name
                    if link.is_symlink():link.rename(profile/(name+'.stale-'+stamp))
        owner.write_text(json.dumps({'host':socket.gethostname(),'profile':str(profile)}),encoding='utf-8')
        args=[candidates[0]['executablePath'],'--user-data-dir='+str(profile),'--no-first-run','--no-default-browser-check','--window-size=1440,900','--disable-dev-shm-usage','about:blank']
        # 沙箱统一收口：容器里以 root 跑时先降权再启动，沙箱才是真开着的；
        # 降权不可行才退回恰好一份 --no-sandbox（否则 root 下根本起不来）。
        from myUtils.launch_sandbox import prepare_chromium_launch

        opts, effective_exe = prepare_chromium_launch(
            {'args': args[1:]}, executable_path=args[0], profile_dir=str(profile)
        )
        args = [effective_exe, *opts.get('args', [])]
        _PROCESS=subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
        try:
            code=_PROCESS.wait(timeout=2)
            return {"success":False,"error":"chrome_launch_exited","exit_code":code}
        except subprocess.TimeoutExpired:
            return {"success":True,"running":True}
