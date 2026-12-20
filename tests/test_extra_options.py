"""Check that extra CMake arguments cannot expand target-controlled filenames."""

from __future__ import annotations

import os
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


class ExtraOptionsTests(unittest.TestCase):
    """Use a mock CMake function instead of executing build configuration."""

    def test_whitespace_options_are_literal_arguments(self) -> None:
        """Preserve multiline options without executing or expanding their contents."""
        action = (Path(__file__).parents[1] / "action.yaml").read_text()
        script = textwrap.dedent(
            action.split("        # Add extra options\n")[1].split(
                '        echo "Source directory:'
            )[0]
        )
        helpers = 'CMAKE_ARGS=(); cmake() { printf "<%s>\\n" "$@"; };\n'
        with tempfile.TemporaryDirectory(prefix="cmake-options-test-") as tmp:
            (Path(tmp) / "-DNAME=unexpected").write_text("data\n")
            cases = [
                ("-DNAME=* -DOTHER=1", ["-DNAME=*", "-DOTHER=1"]),
                ("-DX=1\n-DY=2", ["-DX=1", "-DY=2"]),
                ("\n  -DX=1\r\n\t-DY=2\r\n", ["-DX=1", "-DY=2"]),
                ("-DX=1\rtab=2\t-DY=2", ["-DX=1", "tab=2", "-DY=2"]),
                (
                    "-DX=$(touch marker)\n;touch marker",
                    ["-DX=$(touch", "marker)", ";touch", "marker"],
                ),
                ("-DX=`touch marker`", ["-DX=`touch", "marker`"]),
                ("-DX=one\\two", ["-DX=one\\two"]),
                (" \n\t\r\n", []),
            ]
            for value, expected in cases:
                result = subprocess.run(
                    ["bash", "-e", "-c", helpers + script],
                    cwd=tmp,
                    capture_output=True,
                    text=True,
                    env={"PATH": os.environ["PATH"], "EXTRA_OPTIONS": value},
                )
                self.assertEqual(result.returncode, 0, (value, result.stderr))
                self.assertEqual(
                    result.stdout.splitlines(), [f"<{arg}>" for arg in expected] or ["<>"]
                )
                self.assertFalse((Path(tmp) / "marker").exists())


if __name__ == "__main__":
    unittest.main()
