from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import envfile


class EnvFileTests(unittest.TestCase):
    def test_loads_values_without_overriding_real_environment(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / ".env"
            path.write_text(
                "# comment\nA_KEY=one\nB_KEY = \"two words\"\nexport C_KEY='three'\nEMPTY=\nKEEP=file\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"KEEP": "real"}, clear=False):
                for name in ("A_KEY", "B_KEY", "C_KEY", "EMPTY"):
                    os.environ.pop(name, None)
                envfile.load_env(path)
                self.assertEqual(os.environ["A_KEY"], "one")
                self.assertEqual(os.environ["B_KEY"], "two words")
                self.assertEqual(os.environ["C_KEY"], "three")
                self.assertNotIn("EMPTY", os.environ)
                self.assertEqual(os.environ["KEEP"], "real")
                for name in ("A_KEY", "B_KEY", "C_KEY"):
                    os.environ.pop(name, None)

    def test_missing_file_is_ignored(self) -> None:
        envfile.load_env(Path("does-not-exist.env"))


if __name__ == "__main__":
    unittest.main()
