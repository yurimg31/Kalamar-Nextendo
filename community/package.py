"""Build a Windows release from the launcher, pinned engine source and Python libraries."""
import argparse
import importlib.metadata as metadata
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
VERSIONS = {"grpcio": "1.85.4", "protobuf": "7.36.2", "typing-extensions": "4.16.0"}


def assemble(out, libs, launcher):
    out.mkdir(parents=True, exist_ok=False)
    rev = (HERE / "engine-revision").read_text().strip()
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "source.zip"
        subprocess.run(["git", "archive", "--format=zip", "-o", str(archive), rev, "engine"], cwd=ROOT, check=True)
        with zipfile.ZipFile(archive) as z:
            z.extractall(out)
    for name in ("engine-revision", "prepare.py", "Install.cmd", "Setup.ps1", "Start.ps1", "VERSION", "README.md"):
        shutil.copy2(HERE / name, out / name)
    shutil.copy2(ROOT / "LICENSE", out)
    shutil.copytree(HERE / "bridge", out / "bridge", ignore=shutil.ignore_patterns("__pycache__", "test_*.py"))
    (out / "kit").mkdir()
    for name in ("s3_merge.py", "s3_extract.py"):
        shutil.copy2(ROOT / "launcher/kit-tools" / name, out / "kit")
    deps = {d.metadata["Name"].lower().replace("_", "-"): d for d in metadata.distributions(path=[str(libs)])}
    for name, version in VERSIONS.items():
        dist = deps[name]
        if dist.version != version:
            raise ValueError(f"{name} must be {version}")
        for rel in dist.files:
            if Path(rel).is_absolute() or ".." in rel.parts:
                raise ValueError(f"Invalid wheel path: {rel}")
            if "__pycache__" in rel.parts or rel.suffix == ".pyc" or rel.name in ("INSTALLER", "REQUESTED", "direct_url.json"):
                continue
            dest = out / "vendor" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dist.locate_file(rel), dest)
    shutil.copy2(launcher, out / "Kalamar-Nextendo.exe")
    shutil.copy2(ROOT / "launcher/src-tauri/icons/icon.ico", out / "Kalamar-Nextendo.ico")
    (out / "resources").mkdir()
    for name in ("runtime-src.json", "runtime-src.tar.gz"):
        shutil.copy2(ROOT / "launcher/src-tauri/resources" / name, out / "resources")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("output", "libraries", "launcher"):
        p.add_argument(arg, type=Path)
    a = p.parse_args()
    assemble(a.output.resolve(), a.libraries.resolve(), a.launcher.resolve())
