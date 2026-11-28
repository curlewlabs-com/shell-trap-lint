"""Tests for form_base.py: what both forms are judged on fails closed - a
toolchain that cannot be derived stops the lint, and a file that cannot be
read is a finding rather than a skip.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from shell_trap_lint import form_base as base
from shell_trap_lint.test_form import judge_test

TOOLS = base.derive_toolchain()


class TheToolchain(unittest.TestCase):
    def test_a_missing_shfmt_stops_the_gate(self) -> None:
        # Returning 0 here would pass the lint while examining nothing.
        with self.assertRaises(base.ToolchainError):
            base.derive_toolchain("/nonexistent/shfmt")


class ReadingTheFiles(unittest.TestCase):
    def test_an_unreadable_file_names_the_os_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            (finding,) = base.check_files(
                Path(directory), ["missing/unit-test-a.sh"], TOOLS, judge_test
            )
        self.assertIn("No such file", finding.message)

    def test_a_file_that_cannot_be_read(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            findings = base.check_files(
                Path(directory), ["missing/unit-test-a.sh"], TOOLS, judge_test
            )
        self.assertEqual([finding.kind for finding in findings], ["unreadable"])


if __name__ == "__main__":
    unittest.main()
