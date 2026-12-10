"""Compare a prepared Kalamar build with Nextendo's signed game catalog."""
import argparse
import base64
import hashlib
import json
import re
import runpy
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, build_opener

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from login import KALAMAR_CLIENT_ID, NoRedirect, ORIGIN

DEFAULT_ENGINE = Path(__file__).resolve().parent / "Kalamar/engine"
CATALOG_KEY = base64.b64decode("xI+atR6VesrCH89ZDZD4t3WQLcYOFEhk5F0HLMzgWk4=")
PATCH_KEY = base64.b64decode("LAI+Pi+GZtj3p4DpNM5ORBraw1cbZCVSMFgUmAVWNeA=")
MAX_BYTES = 1024 * 1024


def read_catalog(path="game-catalog", key=CATALOG_KEY, kind="game_catalog"):
    request = Request(ORIGIN + "/service-catalog/v1/" + path, headers={
        "Accept": "application/json", "User-Agent": "Kalamar NPLN build check",
        "X-Nextendo-Client-Id": KALAMAR_CLIENT_ID,
    })
    with build_opener(NoRedirect()).open(request, timeout=15) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("catálogo excedeu o tamanho permitido")
    return verified_catalog(json.loads(raw), key, datetime.now(timezone.utc), kind)


def verified_catalog(envelope, key, now, kind="game_catalog"):
    key_id, records = {"game_catalog": ("catalog-key-1", "games"),
                       "npln_patch_catalog": ("npln-patches-key-1", "patches")}[kind]
    if envelope["key_id"] != key_id:
        raise ValueError("chave de catálogo desconhecida")
    payload = base64.b64decode(envelope["payload"], validate=True)
    signature = base64.b64decode(envelope["signature"], validate=True)
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(signature, payload)
    except InvalidSignature:
        raise ValueError("assinatura inválida") from None
    doc = json.loads(payload)
    if (doc["document_type"] != kind or type(doc["revision"]) is not int
            or doc["revision"] < 1 or not isinstance(doc[records], list)):
        raise ValueError("catálogo inválido")
    issued = datetime.fromisoformat(doc["issued_at"])
    expires = datetime.fromisoformat(doc["expires_at"])
    if not issued <= now < expires:
        raise ValueError("catálogo fora do prazo de validade")
    return doc


def accepted_versions(doc, title_id):
    games = [g for g in doc["games"] if title_id.lower() in [t.lower() for t in g["title_ids"]]]
    if len(games) != 1 or games[0]["enabled"] is not True or games[0]["protocol"] != "npln":
        raise ValueError("o título não tem uma entrada NPLN habilitada")
    versions = games[0]["versions"]
    accepted = versions["accepted"]
    if (versions["policy"] != "exact" or not isinstance(accepted, list) or not accepted
            or not all(isinstance(v, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}", v) for v in accepted)):
        raise ValueError("política de versão não reconhecida")
    return accepted


def check_patch_guards(patch, image):
    if patch["module"] != "main" or patch["offset_basis"] != "nso_header_included":
        raise ValueError("formato da correção não reconhecido")
    ips = base64.b64decode(patch["ips32_base64"], validate=True)
    if hashlib.sha256(ips).hexdigest() != patch["sha256"].lower():
        raise ValueError("hash incorreto na correção")
    guards = patch["guards"]
    if not isinstance(guards, list) or not guards:
        raise ValueError("correção sem verificações de conteúdo")
    for guard in guards:
        # Published offsets include the 256-byte NSO header. Nso.image starts at module offset zero.
        start = guard["offset"] - 0x100
        expected = bytes.fromhex(guard["original_hex"])
        if not expected or start < 0 or image[start:start + len(expected)] != expected:
            raise ValueError("conteúdo local diferente do esperado pela correção")
    return len(guards)


def check_patches(work, engine, target):
    module = work / "exefs/main"
    with module.open("rb") as stream:
        header = stream.read(0x60)
    if len(header) != 0x60 or header[:4] != b"NSO0":
        raise ValueError("módulo local inválido")
    build_id = header[0x40:0x60].hex().upper()
    title = target.title_id.lower()
    catalog = read_catalog(f"npln-patches/{title}/{build_id}", PATCH_KEY, "npln_patch_catalog")
    patches = [p for p in catalog["patches"] if p["enabled"] is True and p["title_id"] == title
               and p["build_id"] == build_id and p["game_version"] == target.display_version]
    if not patches:
        raise ValueError("nenhuma correção habilitada para a build local")
    image = runpy.run_path(str(engine / "recomp/nso.py"))["Nso"](str(module)).image
    for patch in patches:
        count = check_patch_guards(patch, image)
        print(f"Correção assinada v{patch['patch_version']}: {count} verificações do módulo original aprovadas.")


def check_build(work, engine=DEFAULT_ENGINE, *, patches=False, expected_version=None):
    targets = runpy.run_path(str(engine / "recomp/targets.py"))
    target_name = json.loads((work / "lift/target.json").read_text())["target"]
    target = targets["get"](target_name)
    if target.family != "splatoon3":
        raise ValueError("a instalação selecionada não é de Splatoon 3")
    if expected_version is not None and target.display_version != expected_version:
        raise ValueError(f"esta edição requer Splatoon 3 {expected_version}")
    if targets["check_exefs"](target, work / "exefs"):
        raise ValueError("os arquivos locais não correspondem ao alvo da recompilação")
    catalog = read_catalog()
    accepted = accepted_versions(catalog, target.title_id)
    print(f"Splatoon 3 instalado: {target.display_version}. "
          f"Catálogo Nextendo assinado (revisão {catalog['revision']}) aceita: {', '.join(accepted)}.")
    if target.display_version not in accepted:
        return False
    if patches:
        check_patches(work, engine, target)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="pasta da build com lift/ e exefs/")
    parser.add_argument("--engine", type=Path, default=DEFAULT_ENGINE, help="pasta de fontes do motor usado na build")
    parser.add_argument("--patches", action="store_true", help="conferir as correções assinadas sem aplicá-las")
    args = parser.parse_args()
    try:
        compatible = check_build(args.work, args.engine, patches=args.patches)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        sys.exit(f"Não foi possível verificar a compatibilidade: {exc}")
    print("Versão aceita para teste de NPLN." if compatible else "Versão incompatível para teste de NPLN.")
    sys.exit(0 if compatible else 2)
