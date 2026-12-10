import base64
from argparse import Namespace
from io import BytesIO
import json
import struct
import subprocess
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from login import LoginError
import testar_conta_no_jogo as game
from testar_conta_no_jogo import account_frame, friend_snapshot, run_game


class GameAccountTest(unittest.TestCase):
    def test_online_free_play_starts_at_the_plaza_without_lan_matchmaking(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            def finished(cmd, **opts):
                self.assertEqual(opts["env"]["KLM_START"], "plaza")
                self.assertEqual(opts["env"]["KLM_LAN"], "off")
                self.assertIn("--nextendo-account-stdin", cmd)
                opts["stdout"].write(b"game recognized an available player account\n")
                return subprocess.CompletedProcess(cmd, 0)
            with patch("testar_conta_no_jogo.subprocess.run", side_effect=finished), patch("builtins.print"):
                run_game(b"test", work, interactive=True)

    def test_native_launcher_handoff_uses_the_same_player_for_game_and_friends(self):
        args = Namespace(jogar=True, launcher=True, rede_do_jogo=False, capturar_tela=False, testar_login_npln=False)
        with tempfile.TemporaryDirectory() as folder:
            profile = Path(folder) / "qa-profile"
            profile.mkdir()
            (profile / "account.uid").write_bytes(bytes(16))
            with (patch.object(game, "PROFILE", profile), patch.object(game, "check_build", return_value=True) as catalog,
                  patch.object(game.sys, "stdin") as pipe, patch.object(game, "player_access") as oauth,
                  patch.object(game, "api_json") as request, patch.object(game, "run_game") as run):
                pipe.buffer = BytesIO(b"test-session")
                grant = {"pid": 23, "expires_in": 60, "nex_token": "nx2.test"}
                request.side_effect = [(grant, 42), {"config": "test"}, {"friends": []}]
                game.play_session(args)
                oauth.assert_not_called()
                catalog.assert_called_once_with(game.DATA, game.HERE.parent / "engine", expected_version="12.0.1")
                payload = run.call_args.args[0][24:].split(b".")[1]
                self.assertEqual(json.loads(base64.urlsafe_b64decode(payload + b"==="))["tv"], "12.0.1")
                self.assertEqual([call.kwargs["bearer"] for call in request.call_args_list], ["test-session"] * 3)
                self.assertEqual([call.args[0] for call in request.call_args_list],
                                 ["/api/nex-token", "/api/developers/network-config", "/api/friends"])
                self.assertTrue(run.call_args.kwargs["interactive"])

    def test_friends_keep_nsa_identity_and_complete_utf8_characters(self):
        row = {"pid": 42, "nsa": "ABC123", "name": "a" * 31 + "é",
               "favorite": True, "presence": {"status": 2, "app_id": "0100C2500FC20000"}}
        data = friend_snapshot({"friends": [row, row, {"pid": 42}]})
        count, identifier, nick, status, same_game, favorite = struct.unpack("<HQ33sBBB", data)
        self.assertEqual((count, identifier, nick.rstrip(b"\0"), status, same_game, favorite),
                         (1, 0xABC123, b"a" * 31, 2, 1, 1))
        self.assertEqual(friend_snapshot({"friends": []}), bytes(2))
        with self.assertRaises(LoginError):
            friend_snapshot({"friends": [{"pid": 42}]})

    def test_handoff_preserves_the_providers_proof_and_lifetime(self):
        grant = {"pid": 17, "nex_token": "nx2.local-test", "expires_in": 32}
        frame = account_frame(grant, "12.0.1", 100, bytes(range(16)))
        magic, pid, expiry, size = struct.unpack("<4sQQI", frame[:24])
        self.assertEqual((magic, pid, expiry, size), (b"KNA1", 17, 132, len(frame) - 24))
        header, payload, signature = frame[24:].split(b".")
        def decode(s):
            return json.loads(base64.urlsafe_b64decode(s + b"==="))
        self.assertEqual(decode(header), {"alg": "RS256", "typ": "id_token"})
        self.assertEqual(decode(payload)["nnex"], grant["nex_token"])
        self.assertEqual(decode(payload)["tv"], "12.0.1")
        self.assertEqual(decode(payload)["exp"], expiry)
        later = account_frame(grant, "12.0.1", 102, bytes(range(16)))[24:].split(b".")[1]
        self.assertEqual(decode(later)["sub"], decode(payload)["sub"])
        self.assertNotEqual(decode(later)["jti"], decode(payload)["jti"])
        self.assertTrue(signature)

    def test_invalid_or_restricted_grant_stays_out_of_the_game(self):
        valid = {"pid": 17, "nex_token": "nx2.test", "expires_in": 30}
        for change in ({"online_blocked": True}, {"pid": False}, {"pid": 2**64},
                       {"expires_in": 0}, {"nex_token": "not-an-nx2"}):
            with self.subTest(change=change), self.assertRaises(LoginError):
                account_frame(valid | change, "12.0.1", 100, bytes(range(16)))
