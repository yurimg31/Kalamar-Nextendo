import base64
import hashlib
import json
import unittest
from datetime import datetime, timezone

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from check_npln_build import accepted_versions, check_patch_guards, verified_catalog


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.now = datetime(2026, 1, 2, tzinfo=timezone.utc)
        self.game = {"title_ids": ["ABCD"], "protocol": "npln", "enabled": True,
                     "versions": {"policy": "exact", "accepted": ["12.0.0"]}}
        self.doc = {"document_type": "game_catalog", "revision": 1, "games": [self.game],
                    "issued_at": "2026-01-01T23:00:00Z", "expires_at": "2026-01-02T23:00:00Z"}

    def envelope(self):
        data = json.dumps(self.doc).encode()
        return {"key_id": "catalog-key-1", "payload": base64.b64encode(data).decode(),
                "signature": base64.b64encode(self.key.sign(data)).decode()}

    def verify(self, envelope):
        return verified_catalog(envelope, self.key.public_key().public_bytes_raw(), self.now)

    def test_exact_version(self):
        versions = accepted_versions(self.verify(self.envelope()), "abcd")
        self.assertIn("12.0.0", versions)
        self.assertNotIn("11.3.0", versions)

    def test_patch_offsets_include_the_header(self):
        patch = {"module": "main", "offset_basis": "nso_header_included", "ips32_base64": "YWJj",
                 "sha256": hashlib.sha256(b"abc").hexdigest(), "guards": [{"offset": 257, "original_hex": "01"}]}
        self.assertEqual(check_patch_guards(patch, b"\x00\x01"), 1)
        with self.assertRaises(ValueError):
            check_patch_guards(patch, b"\x01\x00")
        patch["guards"][0]["offset"] = 255
        with self.assertRaises(ValueError):
            check_patch_guards(patch, b"\x00\x01")

    def test_invalid_signature(self):
        envelope = self.envelope()
        self.game["versions"]["accepted"].append("11.3.0")
        envelope["payload"] = self.envelope()["payload"]
        with self.assertRaisesRegex(ValueError, "assinatura"):
            self.verify(envelope)

    def test_expiry(self):
        self.doc["expires_at"] = self.now.isoformat()
        with self.assertRaisesRegex(ValueError, "validade"):
            self.verify(self.envelope())

    def test_disabled_title(self):
        self.game["enabled"] = False
        with self.assertRaises(ValueError):
            accepted_versions(self.verify(self.envelope()), "abcd")
