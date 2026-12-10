"""Teste local da conta Nextendo no motor do Kalamar-Nextendo."""
import base64
import argparse
from contextlib import ExitStack
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import time
import uuid
import webbrowser

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from check_npln_build import check_build
from login import KALAMAR_CLIENT_ID, LoginError, api_json, player_access

HERE = Path(__file__).resolve().parent
GAME_VERSION = json.loads((HERE / "game-version.json").read_text())["version"]
# These paths are written by setup after validating the selected installation.
RECEIPT = HERE.parent / "installation.json"
SETUP = json.loads(RECEIPT.read_text(encoding="utf-8-sig")) if RECEIPT.is_file() else {}
WORK = Path(SETUP.get("work", HERE.parent / "work"))
DATA = Path(SETUP.get("data", WORK))
PROFILE = Path(SETUP.get("profile", WORK / "profile"))


def encoded(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


def encoded_json(data):
    return encoded(json.dumps(data, separators=(",", ":")).encode("ascii"))


def account_frame(grant, version, now, profile_id):
    proof = grant.get("nex_token")
    pid = grant.get("pid")
    lifetime = grant.get("expires_in")
    if (type(pid) is not int or not 0 < pid < 2**64 or type(lifetime) is not int or lifetime <= 0
            or not isinstance(proof, str) or not re.fullmatch(r"nx2\.[!-~]{1,4090}", proof)):
        raise LoginError("A resposta da Nextendo não trouxe uma credencial de jogo válida com PID e validade.")
    if grant.get("online_blocked") is True:
        raise LoginError("A conta tem uma restrição de jogo online.")
    if len(profile_id) != 16:
        raise LoginError("A identidade local do perfil de teste não está disponível.")
    def identifier(label):
        return hmac.new(profile_id, b"Kalamar Nextendo/" + label, hashlib.sha256).hexdigest()[:32]
    expiry = now + min(10800, lifetime)
    # The outer identity is created locally as documented by Nextendo. The opaque proof stays server-issued.
    # Do not claim paid membership or impersonate the signing key of a distributed Nextendo client.
    claims = {"iss": "https://e0d67c509fb203858ebcb2fe3f88c2aa.baas.nintendo.com", "aud": "ed9e2f05d286f7b8",
              "sub": identifier(b"player/" + str(pid).encode("ascii")), "jti": str(uuid.uuid4()), "di": identifier(b"device"),
              "bs:did": identifier(b"device-account"), "sn": "XAW10000000000", "hm": False,
              "iat": now, "exp": expiry, "tv": version, "nnex": proof}
    content = encoded_json({"alg": "RS256", "typ": "id_token"}) + b"." + encoded_json(claims)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwt = content + b"." + encoded(key.sign(content, padding.PKCS1v15(), hashes.SHA256()))
    if len(jwt) > 8192:
        raise LoginError("A credencial excede o limite do motor.")
    return struct.pack("<4sQQI", b"KNA1", pid, expiry, len(jwt)) + jwt


def compare_session_reports(output):
    prefix = b"[host] nextendo: CreateSession "
    reports = [line[len(prefix):].decode("ascii") for line in output.splitlines() if line.startswith(prefix)]
    for attempt, report in enumerate(reports, 1):
        print(f"Kalamar (relatório {attempt}): {report}")
    if not reports:
        print("Kalamar: nenhum resultado de CreateSession registrado nesta execução.")
    if b"nextendo: matchmaking report could not be decoded" in output:
        print("Kalamar: ao menos um relatório de matchmaking não pôde ser interpretado.")


def friend_snapshot(reply):
    rows = reply.get("friends")
    if not isinstance(rows, list):
        raise LoginError("Resposta de amigos sem lista.")
    records = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        nsa = row.get("nsa")
        if not isinstance(nsa, str) or not re.fullmatch(r"[0-9a-fA-F]{1,16}", nsa):
            continue
        identifier = int(nsa, 16)
        if not identifier or identifier in records:
            continue
        name = row.get("name") or row.get("username") or ""
        nickname = b""
        if isinstance(name, str):
            raw = name.partition("\0")[0].encode("utf-8", "replace")[:32]
            nickname = raw.decode("utf-8", "ignore").encode("utf-8")
        presence = row.get("presence")
        presence = presence if isinstance(presence, dict) else {}
        status = presence.get("status")
        status = status if type(status) is int and status in (1, 2) else 0
        same_game = bool(status and str(presence.get("app_id", "")).lower() == "0100c2500fc20000")
        records[identifier] = struct.pack("<Q33sBBB", identifier, nickname, status, same_game, row.get("favorite") is True)
        if len(records) == 512:
            break
    if rows and not records:
        raise LoginError("A lista recebida não contém identificadores NSA válidos.")
    return struct.pack("<H", len(records)) + b"".join(records.values())


def run_game(frame, work=WORK, *, network=None, clock_sample=None, interactive=False, screenshot=False, friends=None):
    env = os.environ.copy()
    env.update(KLM_LAN="off", KLM_START="plaza" if interactive else "lobby", KLM_GPU="vulkan")
    if interactive and network is not None:
        env["KLM_TRACE_CREATE_SESSION"] = "1"
    translator = Path(SETUP["kalamar"]) / "work/xlate/totk_xlate.exe" if SETUP else work.parent / "xlate/totk_xlate.exe"
    if translator.is_file():
        env.setdefault("KLM_XLATE", str(translator))
    if not interactive:
        env.update(KLM_INPUT="none", KLM_BACKGROUND_WINDOW="1", KLM_ASSUME_FOCUS="1")
    result_log = work / ("lobby-network.log" if network is not None else "lobby-account.log")
    command = [str(work / "build/splat3.exe"), "--nextendo-account-stdin", "--profile",
               str(PROFILE)]
    if not interactive:
        command.extend(["--seconds", "18"])
        if screenshot:
            command.extend(["--shot", str(work / "lobby-screen.png")])
    timeout = None if interactive else 300
    with result_log.open("wb") as log:
        options = dict(cwd=work / "build", env=env, stdout=log, stderr=subprocess.STDOUT)
        if network is None:
            result = subprocess.run(command, input=frame, timeout=timeout, **options)
        else:
            from npln_transport import lobby_route, start_game_process
            from bcat import fetch_snapshot
            with (work.joinpath("lobby-udp.log").open("w", encoding="utf-8") as diagnostic,
                  start_game_process(command, frame, network, clock_sample=clock_sample, route=lobby_route(network),
                                     bcat=fetch_snapshot(), friends=friends, diagnostic=diagnostic,
                                     online_play=interactive, **options) as (result, launch_data)):
                result.communicate(input=launch_data, timeout=timeout)
    output = result_log.read_bytes()
    if interactive and network is not None:
        compare_session_reports(output)
    recognized = b"game recognized an available player account" in output
    print("Conta reconhecida pelo jogo:", "sim" if recognized else "não")
    if network is not None:
        print("Canal HTTP/2 confirmado em resposta ao pedido do jogo:",
              "sim" if b"nextendo: guest network request reached the tenant" in output else "não")
    print("Leitura da credencial solicitada pelo jogo:", "sim" if b"game read its cached ID token" in output else "não")
    if network is not None:
        print("Jogo recebeu o resultado do relógio de rede:", "sim" if b"ntc: game received network time" in output else "não")
        print("Jogo trocou dados TCP com o lobby:",
              "sim" if all(s in output for s in (b"first guest TCP write", b"first guest TCP read")) else "não")
    if b"nifm::HandleNetworkRequestErrorResult -> unavailable" in output:
        print("O jogo chamou o tratamento de erro de rede.")
    if result.returncode:
        raise LoginError(f"O jogo encerrou com código {result.returncode}.")
    if not recognized:
        raise LoginError("O processo encerrou sem o jogo reconhecer a conta.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--testar-login-npln", action="store_true", help="testar também o login direto do jogador via gRPC")
    parser.add_argument("--rede-do-jogo", action="store_true", help="ligar a consulta de rede do lobby ao tenant Nextendo")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--jogar", action="store_true", help="abrir a praça com a conexão Nextendo até fechar o jogo")
    parser.add_argument("--launcher", action="store_true", help=argparse.SUPPRESS)
    mode.add_argument("--capturar-tela", action="store_true", help="salvar a tela final do teste em lobby-screen.png")
    args = parser.parse_args()
    with ExitStack() as resources:
        if args.jogar and os.name == "nt":
            import msvcrt
            guard = resources.enter_context((PROFILE / "nextendo-play.lock").open("a+b"))
            guard.seek(0)
            try:
                msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise LoginError("O perfil Nextendo já está aberto. Feche a outra sessão para continuar.") from None
        if args.launcher and not args.jogar:
            parser.error("--launcher requer --jogar")
        play_session(args)


def play_session(args):
    if args.jogar or args.capturar_tela:
        args.rede_do_jogo = True
    if not check_build(DATA, HERE.parent / "engine", expected_version=GAME_VERSION):
        raise LoginError("Esta versão de jogo não está habilitada no catálogo.")
    scope = "identity friends game.matchmaking" if args.jogar else "identity game.matchmaking"
    if args.launcher:
        access = sys.stdin.buffer.read(8193).decode("ascii")
        if not re.fullmatch(r"[!-~]{1,8192}", access):
            raise LoginError("A sessão recebida do launcher é inválida.")
    else:
        access = player_access(KALAMAR_CLIENT_ID, scope, webbrowser.open, api_json)
    grant, clock_sample = api_json("/api/nex-token", KALAMAR_CLIENT_ID, bearer=access, form={}, with_clock=True)
    config = (api_json("/api/developers/network-config", KALAMAR_CLIENT_ID, bearer=access)
              if args.testar_login_npln or args.rede_do_jogo else None)
    friends = None
    if args.jogar:
        try:
            friends = friend_snapshot(api_json("/api/friends", KALAMAR_CLIENT_ID, bearer=access))
        except LoginError as exc:
            print(f"Lista de amigos indisponível nesta execução. {exc}", flush=True)
    del access
    frame = account_frame(grant, GAME_VERSION, int(time.time()), (PROFILE / "account.uid").read_bytes())
    run_game(frame, network=config if args.rede_do_jogo else None, clock_sample=clock_sample,
             interactive=args.jogar, screenshot=args.capturar_tela, friends=friends)
    if args.testar_login_npln:
        from npln_session import test_player_login
        test_player_login(config, frame[24:])


if __name__ == "__main__":
    try:
        main()
    except (LoginError, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        sys.exit(f"Teste interrompido: {exc}")
