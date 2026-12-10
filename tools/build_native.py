"""Build on the target OS from an explicitly prepared environment; never pip install."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pw_usage_monitor import __version__

def build(output, work):
    output, work = Path(output).resolve(), Path(work).resolve()
    output.mkdir(parents=True, exist_ok=True); work.mkdir(parents=True, exist_ok=True)
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--name", "pw-ai-usage-monitor",
            "--distpath", str(work / "dist"), "--workpath", str(work / "build"), "--specpath", str(work), "--paths", str(ROOT),
            "--collect-all", "keyring", "--collect-all", "tzdata", "--copy-metadata", "keyring", str(ROOT / "tools/native_entry.py")]
    subprocess.run(args, check=True, cwd=ROOT, env={**os.environ, "PYINSTALLER_CONFIG_DIR": str(work / "cache")})
    bundle = work / "dist/pw-ai-usage-monitor"
    staging = work / "release"; staging.mkdir(exist_ok=True)
    shutil.copytree(bundle, staging / "runtime", dirs_exist_ok=True)
    shutil.copy2(ROOT / "README.md", staging / "README.md")
    shutil.copy2(ROOT / "INSTALL.md", staging / "INSTALL.md")
    if os.name == "nt":
        script = '@echo off\n"%~dp0runtime\\pw-ai-usage-monitor.exe" install-local --open-setup\npause\n'
        (staging / "安装.cmd").write_text(script, encoding="utf-8")
    else:
        script = '#!/bin/sh\nset -eu\nTASK_PACKAGE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\nexec "$TASK_PACKAGE_DIR/runtime/pw-ai-usage-monitor" install-local --open-setup\n'
        (staging / "安装.command").write_text(script, encoding="utf-8")
        (staging / "安装.command").chmod(0o755)
    manifest = {"version": __version__, "platform": sys.platform, "architecture": platform.machine(), "python_bundled": True,
                "signed_by_developer": False, "real_mail_verified": False, "files": {p.relative_to(staging).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in staging.rglob("*") if p.is_file() and p.name != "manifest.json"}}
    (staging / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    target = output / f"pw-ai-usage-monitor-{__version__}-{sys.platform}-{platform.machine()}.zip"
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for path in sorted(staging.rglob("*")):
            if path.is_file(): z.write(path, "pw-ai-usage-monitor/" + path.relative_to(staging).as_posix())
    return {"path": str(target), "sha256": hashlib.sha256(target.read_bytes()).hexdigest(), "manifest": manifest | {"files": len(manifest["files"])}}

if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("--output", required=True); parser.add_argument("--work", required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.output, args.work), ensure_ascii=False, indent=2))
