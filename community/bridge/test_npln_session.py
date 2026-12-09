import unittest
from unittest.mock import MagicMock, patch

from login import LoginError, SPLATOON3_NPLN_HOST
import npln_session as session


class PlayerSessionTest(unittest.TestCase):
    def exchange(self, user, token):
        config = {"ca_pem": "test-ca"}
        _, response = session.message_types()
        reply = response()
        reply.token.user, reply.token.access_token = user, token
        channel = MagicMock()
        call = channel.__enter__.return_value.unary_unary.return_value
        call.return_value = reply
        with patch.object(session, "check_network_config", return_value=("nex.nextendo.network", None)), \
             patch.object(session.grpc, "secure_channel", return_value=channel) as connect, patch("builtins.print"):
            session.test_player_login(config, b"fake-for-local-test")
        self.assertEqual(connect.call_args.args[0], "nex.nextendo.network:443")
        self.assertIn(("grpc.ssl_target_name_override", SPLATOON3_NPLN_HOST), connect.call_args.kwargs["options"])
        self.assertEqual(call.call_args.args[0].external_id_token.nsa_id_token, "fake-for-local-test")
        self.assertEqual(call.call_args.kwargs["metadata"], (("npln-tenant-id", session.TENANT),))

    def test_token_and_own_tenant_required(self):
        prefix = "tenants/" + session.TENANT + "/users/"
        self.exchange(prefix + "local-player", "fixture")
        for user, token in [(prefix, "fixture"), ("tenants/other/users/test", "fixture"), (prefix + "test", "")]:
            with self.subTest(user=user), self.assertRaises(LoginError):
                self.exchange(user, token)
