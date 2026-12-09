import hashlib
import io
import struct
import unittest
import zipfile

from bcat import MAX_DOWNLOAD, MAX_FILE_DATA, snapshot
from login import LoginError


def package(entries):
    dest = io.BytesIO()
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries:
            archive.writestr(name, content)
    return dest.getvalue()


class BcatTest(unittest.TestCase):
    def test_frame_preserves_directory_name_digest_and_data(self):
        data = b"sample"
        frame = snapshot(package([("us-default/summary.yml", data)]))
        count, directory, name, digest, size = struct.unpack("<B32s32s16sI", frame[:85])
        self.assertEqual((count, directory.rstrip(b"\0"), name.rstrip(b"\0"), digest, size, frame[85:]),
                         (1, b"us-default", b"summary.yml", hashlib.md5(data).digest(), len(data), data))

    def test_rejects_invalid_paths_empty_archives_and_oversized_content(self):
        for entries in ([], [("../bad", b"x")], [("/etc/file", b"x")], [("us/a/b", b"x")],
                        [("us/a", bytes(MAX_FILE_DATA)), ("us/b", b"x")]):
            with self.subTest(names=[k for k, _ in entries]), self.assertRaises(LoginError):
                snapshot(package(entries))

    def test_four_regions_can_cross_the_old_limit(self):
        content = bytes(2 * 1024 * 1024 + 1)
        entries = [(region + "-default/sample", content) for region in ("ap", "eu", "jp", "us")]
        frame = snapshot(package(entries))
        self.assertEqual(frame[0], 4)
        self.assertEqual(len(frame), 1 + 4 * (84 + len(content)))

    def test_oversized_download_is_rejected_before_opening_the_zip(self):
        with self.assertRaises(LoginError):
            snapshot(bytes(MAX_DOWNLOAD + 1))
