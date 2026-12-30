"""Runs the test of the page's Clean up (clean_test.js) when Node is on this machine."""
import shutil
import subprocess
import unittest
from pathlib import Path


class CleanTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_clean_up(self):
        done = subprocess.run(["node", str(Path(__file__).with_name("clean_test.js"))], capture_output=True, text=True)
        self.assertEqual(0, done.returncode, done.stderr)
