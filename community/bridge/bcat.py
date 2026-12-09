"""Read the public Splatoon 3 delivery package into a bounded guest snapshot."""
import hashlib
import io
import re
import struct
from urllib.request import Request, build_opener
import zipfile

from login import KALAMAR_CLIENT_ID, LoginError, NoRedirect, ORIGIN

# The native BCAT reader applies the same cumulative file-data limit. ZIP
# headers can make the download larger than the files it contains.
MAX_FILE_DATA = 16 * 1024 * 1024
MAX_DOWNLOAD = MAX_FILE_DATA + 1024 * 1024


def snapshot(data):
    if len(data) > MAX_DOWNLOAD:
        raise LoginError("Pacote BCAT grande demais.")
    result = bytearray()
    seen = set()
    total = 0
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for entry in archive.infolist():
            if entry.is_dir():
                continue
            match = re.fullmatch(r"([a-zA-Z0-9_-]{1,31})/([a-zA-Z0-9_][a-zA-Z0-9_.-]{0,30})", entry.filename)
            total += entry.file_size
            if (not match or entry.filename in seen or len(seen) >= 64 or total > MAX_FILE_DATA
                    or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise LoginError("Formato do pacote BCAT incompatível.")
            content = archive.read(entry)
            directory, name = (s.encode("ascii") for s in match.groups())
            digest = hashlib.md5(content, usedforsecurity=False).digest()
            result.extend(struct.pack("<32s32s16sI", directory, name, digest, len(content)))
            result.extend(content)
            seen.add(entry.filename)
    if not seen:
        raise LoginError("Pacote BCAT vazio.")
    return bytes([len(seen)]) + result


def fetch_snapshot():
    req = Request(ORIGIN + "/api/bcat/0100C2500FC20000", headers={
        "User-Agent": "Kalamar BCAT test", "X-Nextendo-Client-Id": KALAMAR_CLIENT_ID,
        "Accept": "application/zip",
    })
    with build_opener(NoRedirect()).open(req, timeout=20) as response:
        if response.status != 200:
            raise LoginError("A Nextendo não publicou um pacote BCAT para este jogo.")
        try:
            return snapshot(response.read(MAX_DOWNLOAD + 1))
        except (zipfile.BadZipFile, RuntimeError) as exc:
            raise LoginError("O pacote BCAT recebido é inválido.") from exc
