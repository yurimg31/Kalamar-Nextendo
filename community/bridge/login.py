"""Teste de autenticação do cliente público do projeto Kalamar."""

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import socket
import ssl
import sys
import time
import webbrowser
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


ORIGIN = "https://nextendo.network"
KALAMAR_CLIENT_ID = "nxc_8teyYl1SXy_t"
CALLBACK_TIMEOUT_SECONDS = 180
SPLATOON3_NPLN_HOST = "t-dce9377b-lp1.lp1.t.npln.srv.nintendo.net"


class LoginError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def response_clock(headers, elapsed):
    """A fresh UTC sample from the authenticated HTTPS response, anchored to the monotonic clock."""
    if elapsed > 5 or headers.get("Age", "0") != "0":
        return None
    try:
        stamp = parsedate_to_datetime(headers.get("Date", ""))
        if stamp.utcoffset() is None or stamp.utcoffset().total_seconds() != 0:
            return None
        seconds = int(stamp.timestamp())
        if not 946684800 <= seconds < 4102444800:
            return None
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return seconds, time.monotonic()


def api_json(path, client_id, *, form=None, bearer=None, with_clock=False):
    headers = {"Accept": "application/json", "X-Nextendo-Client-Id": client_id,
               "User-Agent": "Kalamar-Nextendo-Login/0.1 (desktop PKCE test)"}
    data = None
    if form is not None:
        data = urlencode(form).encode("ascii")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if bearer is not None:
        headers["Authorization"] = "Bearer " + bearer
    request = Request(ORIGIN + path, data=data, headers=headers)
    limit = 2 * 1024 * 1024 if path == "/api/friends" else 64 * 1024
    started = time.monotonic()
    try:
        with build_opener(NoRedirect()).open(request, timeout=20) as response:
            sample = response_clock(response.headers, time.monotonic() - started) if with_clock else None
            body = response.read(limit + 1)
    except HTTPError as exc:
        detail = ""
        with exc:
            if exc.headers.get("cf-mitigated") == "challenge":
                detail = " O gateway solicitou uma verificação interativa."
            elif exc.headers.get_content_type() == "application/json":
                try:
                    reply = json.loads(exc.read(16384))
                except (ValueError, RecursionError):
                    reply = {}
                error = reply.get("error") if isinstance(reply, dict) else None
                if isinstance(error, str) and error in {
                    "invalid_grant", "invalid_request", "invalid_client", "unauthorized_client",
                    "access_denied", "consent_required", "invalid_scope", "redirect_uri_mismatch",
                }:
                    detail = f" Motivo OAuth: {error}."
        raise LoginError(f"{path} retornou HTTP {exc.code}.{detail}") from None
    except (URLError, OSError, HTTPException):
        raise LoginError(f"Falha na conexão HTTPS com {path}.") from None
    if len(body) <= limit:
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict):
                return (parsed, sample) if with_clock else parsed
        except (ValueError, RecursionError):
            pass
    raise LoginError(f"Resposta JSON inválida em {path}.")


class Callback(BaseHTTPRequestHandler):
    timeout = 2

    def log_message(self, *args):
        pass  # A URL de retorno contém um código de uso único.

    def do_GET(self):
        url = urlsplit(self.path)
        if self.headers.get("Host") != self.server.authority or url.path != "/callback":
            self.send_error(404)
            return
        query = parse_qs(url.query, keep_blank_values=True)
        states = query.get("state", [])
        if (len(states) != 1 or not states[0].isascii()
                or not secrets.compare_digest(states[0], self.server.state)):
            self.send_error(400)
            return
        codes = query.get("code", [])
        if "error" in query:
            self.server.denied = True
        elif len(codes) == 1 and codes[0]:
            self.server.code = codes[0]
        else:
            self.send_error(400)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write("Pode fechar esta aba e voltar ao terminal.".encode())


def authorize(client_id, scope, open_browser=webbrowser.open):
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    port = 47823 if client_id == KALAMAR_CLIENT_ID else 0
    with HTTPServer(("127.0.0.1", port), Callback) as server:
        server.authority = f"127.0.0.1:{server.server_port}"
        redirect = f"http://{server.authority}/callback"
        server.state = secrets.token_urlsafe(32)
        server.code = None
        server.denied = False
        server.timeout = 0.5
        params = {"client_id": client_id, "response_type": "code", "redirect_uri": redirect,
                  "scope": scope, "state": server.state, "code_challenge": challenge,
                  "code_challenge_method": "S256"}
        if not open_browser(ORIGIN + "/oauth/authorize?" + urlencode(params)):
            raise LoginError("Não foi possível abrir o navegador padrão.")
        deadline = time.monotonic() + CALLBACK_TIMEOUT_SECONDS
        while not server.code and not server.denied and time.monotonic() < deadline:
            server.handle_request()
        if server.denied:
            raise LoginError("A autorização foi recusada.")
        if not server.code:
            raise LoginError("O navegador não retornou a autorização em três minutos.")
        return {"grant_type": "authorization_code", "client_id": client_id, "code": server.code,
                "redirect_uri": redirect, "code_verifier": verifier}


def check_network_config(config):
    host = config.get("server_host")
    if not isinstance(host, str) or len(host) > 253 or not all(
        re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
        for label in host.split(".")
    ):
        raise LoginError("A configuração NPLN não trouxe um server_host válido.")
    pem = config.get("ca_pem")
    if not isinstance(pem, str) or "-----BEGIN CERTIFICATE-----" not in pem:
        raise LoginError("A configuração NPLN não trouxe ca_pem em formato PEM.")
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    try:
        tls.load_verify_locations(cadata=pem)
    except (ValueError, ssl.SSLError):
        raise LoginError("O certificado em ca_pem não pôde ser carregado.") from None
    if not tls.cert_store_stats()["x509_ca"]:
        raise LoginError("O campo ca_pem não contém uma autoridade certificadora.")
    return host, tls


def test_lobby_transport(host, tls):
    tls.set_alpn_protocols(["h2"])
    try:
        with socket.create_connection((host, 443), timeout=12) as tcp:
            with tls.wrap_socket(tcp, server_hostname=SPLATOON3_NPLN_HOST) as channel:
                if channel.selected_alpn_protocol() != "h2":
                    raise LoginError("O TLS foi validado, mas o servidor não negociou HTTP/2.")
                return channel.version()
    except ssl.SSLCertVerificationError as exc:
        raise LoginError(f"O certificado do lobby não passou na verificação: {exc.verify_message}.") from None
    except OSError as exc:
        raise LoginError(f"Falha na conexão com o lobby: {exc}.") from None


def player_access(client_id, scope, open_browser, request):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", client_id):
        raise LoginError("Informe o Client ID público registrado para este projeto.")
    form = authorize(client_id, scope, open_browser)
    tokens = request("/api/oauth/token", client_id, form=form)
    bearer = tokens.get("access_token")
    if not isinstance(bearer, str) or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", bearer):
        raise LoginError("A resposta OAuth não trouxe um token de acesso válido.")
    profile = request("/api/oauth/userinfo", client_id, bearer=bearer)
    if not isinstance(profile.get("username"), str) or not profile["username"].strip():
        raise LoginError("O serviço de identidade não confirmou o nome do jogador.")
    return bearer


def login(client_id, matchmaking=False, *, network_config=False, lobby_transport=False,
          open_browser=webbrowser.open, request=api_json):
    network_config = network_config or lobby_transport
    scope = "identity game.matchmaking" if matchmaking or network_config else "identity"
    bearer = player_access(client_id, scope, open_browser, request)
    if matchmaking or network_config:
        game = request("/api/nex-token", client_id, bearer=bearer, form={} if network_config else None)
        if not isinstance(game.get("nex_token"), str) or not game["nex_token"].strip():
            raise LoginError("O serviço não retornou a credencial de jogo solicitada.")
    if network_config:
        config = request("/api/developers/network-config", client_id, bearer=bearer)
        host, tls = check_network_config(config)
        if lobby_transport:
            return test_lobby_transport(host, tls)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client-id", default=os.getenv("KALAMAR_NEXTENDO_CLIENT_ID", KALAMAR_CLIENT_ID),
                        help="Client ID público registrado no Nextendo Developers")
    parser.add_argument("--matchmaking", action="store_true",
                        help="solicitar também a permissão e a credencial de jogo documentada")
    parser.add_argument("--network-config", action="store_true",
                        help="testar a emissão via POST e ler o endereço e a CA do Nextendo")
    parser.add_argument("--lobby-transport", action="store_true",
                        help="verificar o certificado do lobby de Splatoon 3 e negociar HTTP/2")
    args = parser.parse_args()
    try:
        version = login(args.client_id, args.matchmaking, network_config=args.network_config,
                        lobby_transport=args.lobby_transport)
    except (LoginError, OSError) as error:
        print(f"Falha no login: {error}", file=sys.stderr)
        return 1
    print("Identidade confirmada pelo Nextendo.")
    if args.lobby_transport:
        print(f"Credencial de jogo recebida. Certificado do lobby validado. Protocolo: {version}, HTTP/2.")
    elif args.network_config:
        print("Credencial recebida via POST. Endereço de servidor recebido e CA carregada em memória.")
    elif args.matchmaking:
        print("Credencial de jogo recebida. A compatibilidade com o lobby NPLN exige um teste separado.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
