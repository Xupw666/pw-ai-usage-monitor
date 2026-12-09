"""Install this already-downloaded native bundle into a per-user version folder."""
import hashlib
import os
from pathlib import Path
import shutil
import sys
from . import __version__
from .core import atomic

def install_local():
    if not getattr(sys, "frozen", False):
        raise ValueError("此命令仅用于免装Python的完整发布包")
    source = Path(sys.executable).parent
    fingerprint = hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest()[:12]
    base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "Pw-Ai Usage Monitor" if os.name == "nt" else Path.home() / "Applications/Pw-Ai Usage Monitor"
    destination = base / "versions" / (__version__ + "-" + fingerprint)
    if not destination.exists():
        temp = destination.with_name(destination.name + ".installing")
        if temp.exists(): raise ValueError("存在上次未完成的安装目录，请先检查后重试")
        shutil.copytree(source, temp)
        temp.rename(destination)
    executable = destination / Path(sys.executable).name
    if os.name == "nt":
        launcher = base / "打开配置.cmd"
        atomic(launcher, '@echo off\n"' + str(executable) + '" setup --open-browser\n')
    else:
        import shlex
        launcher = base / "打开配置.command"
        atomic(launcher, "#!/bin/sh\nexec " + shlex.quote(str(executable)) + " setup --open-browser\n")
        launcher.chmod(0o700)
    return {"installed": True, "executable": str(executable), "launcher": str(launcher), "note": "已安装程序；在本机配置页完成设备、邮箱和后台任务接入"}
