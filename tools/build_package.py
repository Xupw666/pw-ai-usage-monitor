"""Pure stdlib, allowlisted source bundle. No install/download or real data."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pw_usage_monitor import __version__
from pw_usage_monitor.integration import SKILL, RULE

def build(output):
    output = Path(output); output.mkdir(parents=True, exist_ok=True)
    files = {}
    for name in ("README.md", "INSTALL.md", "pyproject.toml", ".gitignore", "requirements-build.txt", ".github/workflows/native.yml"):
        files[name] = (ROOT / name).read_bytes()
    for directory in ("pw_usage_monitor", "tests", "tools"):
        for path in sorted((ROOT / directory).rglob("*.py")):
            if path.is_symlink(): raise ValueError("发布源码不允许符号链接")
            files[path.relative_to(ROOT).as_posix()] = path.read_bytes()
    for tool in ("codex", "claude", "antigravity"):
        files[f"skills/{tool}/pw-ai-usage-monitor/SKILL.md"] = SKILL.encode()
        files[f"skills/{tool}/pw-ai-usage-monitor/references/rule-preview.md"] = RULE.encode()
    manifest = {"product": "Pw-Ai Usage Monitor", "version": __version__, "format": "source", "requires": "Python >=3.11 + dependencies", "files": {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}, "acceptance": {"macos": "pending_real_install", "windows": "pending_real_install", "gmail": "pending_authorization", "antigravity": "pending_real_tool"}}
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2).encode()
    destination = output / f"pw-ai-usage-monitor-{__version__}-source.zip"
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items(): archive.writestr("pw-ai-usage-monitor/" + name, data)
    return {"path": str(destination), "files": len(files), "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(), "format": "source-not-native"}

if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("--output", type=Path, required=True)
    print(json.dumps(build(parser.parse_args().output), ensure_ascii=False, indent=2))
