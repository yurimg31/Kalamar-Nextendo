from pathlib import Path
import tempfile
import unittest

from prepare import prepare_profile


class PlayerProfileTests(unittest.TestCase):
    def test_import_and_update_keep_the_same_character(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "older-game" / "qa-profile"
            uid = bytes(range(16))
            slot = Path("save") / uid[::-1].hex()
            files = {
                Path("account.uid"): uid,
                slot / "save.dat": b"first character",
                slot / "photo" / "example": b"photo",
                Path("save-tx/ready-1/save.dat"): b"pending commit",
                Path("cache/0/replay/example"): b"replay",
                Path("playtime.txt"): b"42",
            }
            for path, content in files.items():
                (source / path).parent.mkdir(parents=True, exist_ok=True)
                (source / path).write_bytes(content)
            profile = prepare_profile(root / "profile", import_from=source)
            for path, content in files.items():
                self.assertEqual((profile / path).read_bytes(), content)
            (profile / slot / "save.dat").write_bytes(b"later progress")
            prepare_profile(profile, import_from=source)
            selected = prepare_profile(root / "another-install", previous=profile)
            self.assertEqual(selected, profile)
            self.assertEqual((selected / slot / "save.dat").read_bytes(), b"later progress")
            self.assertEqual((source / slot / "save.dat").read_bytes(), b"first character")
            self.assertFalse((root / "another-install").exists())

    def test_missing_identity_does_not_start_a_new_character(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = prepare_profile(root / "profile")
            (profile / "account.uid").unlink()
            for previous in (None, profile):
                with self.assertRaises(ValueError):
                    prepare_profile(profile, previous=previous)
            self.assertFalse((profile / "account.uid").exists())

    def test_unmatched_import_leaves_no_partial_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = prepare_profile(root / "old")
            with self.assertRaises(ValueError):
                prepare_profile(root / "new", import_from=source)
            self.assertFalse((root / "new").exists())


if __name__ == "__main__":
    unittest.main()
