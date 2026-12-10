"""Prepare a private Nextendo build using a player's existing Kalamar toolchain."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

GAME = json.loads((Path(__file__).resolve().parent / "bridge/game-version.json").read_text())
VERSION = GAME["version"]
TARGET = GAME["target"]
ROMFS = GAME["romfs_sha256"]


def write_json(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def prepare_profile(destination, previous=None, import_from=None):
    if previous is not None:
        if not previous.is_absolute() or not (previous / "account.uid").is_file():
            raise ValueError("The previous player profile is unavailable. Reconnect its drive or restore the profile from backup.")
        destination = previous
    elif not destination.exists():
        with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
            stage = Path(temp) / "profile"
            stage.mkdir()
            if import_from is None:
                (stage / "account.uid").write_bytes(os.urandom(16))
            else:
                uid = (import_from / "account.uid").read_bytes()
                slot = uid[::-1].hex()
                save = import_from / "save" / slot
                if len(uid) != 16 or not (save / "save.dat").is_file():
                    raise ValueError("The selected save does not match its player identifier.")
                (stage / "account.uid").write_bytes(uid)
                shutil.copytree(save, stage / "save" / slot)
                for name in ("cache", "save-backup", "save-tx"):
                    if (import_from / name).is_dir():
                        shutil.copytree(import_from / name, stage / name)
                if (import_from / "playtime.txt").is_file():
                    shutil.copy2(import_from / "playtime.txt", stage / "playtime.txt")
            stage.rename(destination)
    if not (destination / "account.uid").is_file() or (destination / "account.uid").stat().st_size != 16:
        raise ValueError("Restore the player profile's account.uid from backup to use its existing save.")
    return destination


def prepare(package, kalamar, base=None, update=None, keys=None, previous_profile=None, import_profile=None):
    engine = package / "engine"
    tools = kalamar / "tools"
    execute = lambda args: subprocess.run([sys.executable, "-B", *map(str, args)], cwd=engine, check=True)
    rev = (package / "engine-revision").read_text().strip()
    if len(rev) != 40 or any(c not in "0123456789abcdef" for c in rev):
        raise ValueError("Invalid engine revision")
    private = kalamar / "nextendo-community"
    work = private / rev
    work.mkdir(parents=True, exist_ok=True)
    data = private / f"game-{VERSION}"
    profile = private / "profile"
    available = kalamar / f"work/splatoon3-{VERSION}"
    registry = runpy.run_path(str(engine / "recomp/targets.py"))
    target = registry["get"](TARGET)

    def check_code(folder):
        if not all((folder / name).is_file() for name in ("main", "sdk", "rtld", "main.npdm")):
            raise ValueError(f"Incomplete ExeFS for Splatoon 3 {VERSION}")
        if registry["check_exefs"](target, folder):
            raise ValueError(f"Select the Splatoon 3 {VERSION} update for Nextendo")

    if not data.is_dir():
        with tempfile.TemporaryDirectory(dir=private) as temp:
            staging = Path(temp) / "game"
            staging.mkdir()
            if (available / "exefs/main").is_file():
                check_code(available / "exefs")
                shutil.copytree(available / "exefs", staging / "exefs")
                shutil.copytree(available / "romfs", staging / "romfs")
            else:
                if not all(p and p.is_file() for p in (base, update, keys)):
                    raise ValueError(f"Select your base game, update {VERSION} and keys")
                vendor = engine / "tools/vendor/macnativegames"
                execute([package / "kit/s3_extract.py", update, keys, staging / "exefs", vendor])
                check_code(staging / "exefs")
                execute([package / "kit/s3_merge.py", base, update, keys, tools / "bin/hactool.exe",
                         staging / "romfs", vendor, "--in-place"])
            with (staging / "romfs/romfs.bin").open("rb") as image:
                if hashlib.file_digest(image, "sha256").hexdigest() != ROMFS:
                    raise ValueError(f"The installed RomFS does not match Splatoon 3 {VERSION}")
            index = json.loads((staging / "romfs/index.json").read_text())
            if index.get("romfs_sha256") != ROMFS or not index.get("files"):
                raise ValueError("Invalid RomFS index")
            (staging / "lift").mkdir()
            write_json(staging / "lift/target.json", {"target": TARGET})
            staging.rename(data)
    check_code(data / "exefs")
    profile = prepare_profile(profile, previous_profile, import_profile)
    if not (work / "ready.json").is_file() or not (work / "build/splat3.exe").is_file():
        gen = work / "lift"
        existing = available / "lift"
        if ((existing / "target.json").is_file()
                and all((existing / m / "manifest.json").is_file() for m in target.modules)
                and json.loads((existing / "target.json").read_text()).get("target") == TARGET):
            gen = existing
        else:
            execute([engine / "recomp/gen.py", "--target", TARGET, "--exefs", data / "exefs", "--out", gen,
                     "--jobs", min(os.cpu_count() or 1, 4)])
        execute([engine / "tools/build_game.py", "--version", TARGET, "--gen", gen, "--out", work / "build",
                 "--exefs", data / "exefs", "--romfs", data / "romfs", "--profile", profile,
                 "--toolchain", tools / "llvm", "--deps", tools / "deps", "--ninja", tools / "bin/ninja.exe"])
        write_json(work / "ready.json", {"engine": rev})
    write_json(package / "installation.json", {k: str(v) for k, v in
               dict(kalamar=kalamar, work=work, data=data, profile=profile).items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("kalamar", type=Path)
    for key in ("base", "update", "keys"):
        parser.add_argument("--" + key, type=Path)
    profiles = parser.add_mutually_exclusive_group()
    profiles.add_argument("--previous-profile", type=Path)
    profiles.add_argument("--import-profile", type=Path)
    args = parser.parse_args()
    prepare(Path(__file__).resolve().parent, args.kalamar.resolve(), args.base, args.update, args.keys,
            args.previous_profile, args.import_profile)
