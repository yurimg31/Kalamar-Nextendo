"""Check LLVM tool preference and the Linux system-archiver fallback without installed tools."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import build_game


class ToolPaths(unittest.TestCase):
    def test_llvm_preferred(self):
        with patch("shutil.which", side_effect=lambda name: {
            "llvm-ar": "/tools/llvm-ar", "ar": "/tools/ar"}.get(name)):
            self.assertEqual(build_game.on_path("llvm-ar", "ar"), Path("/tools/llvm-ar"))

    def test_system_archiver_without_llvm_alias(self):
        with patch("shutil.which", side_effect=lambda name: "/usr/bin/ar" if name == "ar" else None):
            self.assertEqual(build_game.on_path("llvm-ar", "ar"), Path("/usr/bin/ar"))

    def test_missing_tools_keep_primary_diagnostic_path(self):
        with patch("shutil.which", return_value=None):
            self.assertEqual(build_game.on_path("llvm-ar", "ar"), Path("/usr/bin/llvm-ar"))

    def test_existing_single_tool_lookup(self):
        with patch("shutil.which", return_value="/tools/clang"):
            self.assertEqual(build_game.on_path("clang"), Path("/tools/clang"))


if __name__ == "__main__":
    unittest.main()
