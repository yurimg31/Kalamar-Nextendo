import base64
import hashlib
import unittest
from unittest.mock import MagicMock, patch
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import ProxyHandler, build_opener

import login


class TestLogin(unittest.TestCase):
    def test_clock_sample_requires_fresh_utc_response(self):
        headers = {"Date": "Sun, 01 Jan 2023 00:00:00 GMT"}
        with patch.object(login.time, "monotonic", return_value=17):
            self.assertEqual(login.response_clock(headers, 0.1), (1672531200, 17))
        for bad in ({}, {"Date": "not a date"}, {"Date": "Sun, 01 Jan 2023 00:00:00"},
                    headers | {"Age": "3600"}):
            self.assertIsNone(login.response_clock(bad, 0.1))
        self.assertIsNone(login.response_clock(headers, 6))

    def exercise(self, matchmaking=False, deny=False, missing_game_token=False, network_config=False):
        calls = []
        params = {}
        callback_result = []
        local_http = build_opener(ProxyHandler({}))

        def visit_callback():
            redirect = params["redirect_uri"][0]
            state = params["state"][0]
            self.assertEqual(urlsplit(redirect).hostname, "127.0.0.1")
            self.assertEqual(urlsplit(redirect).path, "/callback")
            for invalid in ({"state": "outro", "code": "a"}, {"state": state, "code": ["a", "b"]}):
                with self.assertRaises(HTTPError) as rejected:
                    local_http.open(redirect + "?" + urlencode(invalid, doseq=True), timeout=3)
                self.assertEqual(rejected.exception.code, 400)
                rejected.exception.close()
            query = {"error": "access_denied"} if deny else {"code": "codigo-de-teste"}
            query["state"] = state
            with local_http.open(redirect + "?" + urlencode(query), timeout=3) as accepted:
                self.assertEqual(accepted.status, 200)

        def browser(url):
            self.assertEqual(url.split("?")[0], "https://nextendo.network/oauth/authorize")
            params.update(parse_qs(urlsplit(url).query))
            self.assertEqual(params["code_challenge_method"], ["S256"])
            self.assertEqual(params["scope"], ["identity game.matchmaking" if matchmaking or network_config else "identity"])
            callback_result.append(pool.submit(visit_callback))
            return True

        def request(path, client_id, *, form=None, bearer=None):
            calls.append(path)
            self.assertEqual(client_id, "teste-local")
            if path == "/api/oauth/token":
                self.assertEqual(form["code"], "codigo-de-teste")
                self.assertEqual(form["redirect_uri"], params["redirect_uri"][0])
                digest = hashlib.sha256(form["code_verifier"].encode()).digest()
                self.assertEqual(base64.urlsafe_b64encode(digest).decode().rstrip("="), params["code_challenge"][0])
                return {"access_token": "simulado"}
            self.assertEqual(bearer, "simulado")
            if path == "/api/oauth/userinfo":
                return {"username": "Teste"}
            if path == "/api/developers/network-config":
                self.assertIsNone(form)
                return {"server_host": "server.example", "ca_pem": "invalid"}
            self.assertEqual(path, "/api/nex-token")
            self.assertEqual(form, {} if network_config else None)
            return {} if missing_game_token else {"nex_token": "simulado-jogo"}

        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(login, "CALLBACK_TIMEOUT_SECONDS", 5):
            try:
                login.login("teste-local", matchmaking, network_config=network_config, open_browser=browser, request=request)
            finally:
                callback_result[0].result(timeout=5)
                if deny:
                    self.assertEqual(calls, [])
        return calls

    def test_identity_only(self):
        self.assertEqual(self.exercise(), ["/api/oauth/token", "/api/oauth/userinfo"])

    def test_game_credential(self):
        self.assertEqual(self.exercise(matchmaking=True), ["/api/oauth/token", "/api/oauth/userinfo", "/api/nex-token"])

    def test_consent_denied(self):
        with self.assertRaisesRegex(login.LoginError, "recusada"):
            self.exercise(deny=True)

    def test_network_config_flow(self):
        with patch.object(login, "check_network_config", return_value=("server.example", None)) as check:
            self.assertEqual(self.exercise(network_config=True), [
                "/api/oauth/token", "/api/oauth/userinfo", "/api/nex-token", "/api/developers/network-config"])
            check.assert_called_once_with({"server_host": "server.example", "ca_pem": "invalid"})

    def test_network_config_rejects_missing_ca(self):
        with self.assertRaisesRegex(login.LoginError, "ca_pem"):
            self.exercise(network_config=True)

    def test_lobby_negotiates_h2_using_the_game_hostname(self):
        tls = MagicMock()
        channel = tls.wrap_socket.return_value.__enter__.return_value
        channel.version.return_value = "TLSv1.3"
        with patch.object(login.socket, "create_connection") as connect:
            channel.selected_alpn_protocol.return_value = "h2"
            self.assertEqual(login.test_lobby_transport("server.example", tls), "TLSv1.3")
            connect.assert_called_once_with(("server.example", 443), timeout=12)
            tls.set_alpn_protocols.assert_called_once_with(["h2"])
            tls.wrap_socket.assert_called_once_with(connect.return_value.__enter__.return_value,
                                                    server_hostname=login.SPLATOON3_NPLN_HOST)
            channel.selected_alpn_protocol.return_value = None
            with self.assertRaisesRegex(login.LoginError, "HTTP/2"):
                login.test_lobby_transport("server.example", tls)

    def test_missing_game_credential(self):
        with self.assertRaisesRegex(login.LoginError, "credencial"):
            self.exercise(matchmaking=True, missing_game_token=True)

    def test_registration_required_before_opening_browser(self):
        with self.assertRaisesRegex(login.LoginError, "Client ID"):
            login.login("", open_browser=lambda url: self.fail("Navegador aberto sem cadastro"))


if __name__ == "__main__":
    unittest.main()
