#!/usr/bin/env python3
"""Exercise the publication check against a disposable repository."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


CHECK = Path(__file__).with_name("check-public-tree").resolve()


class PublicationCheck(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "fixture@example.net")
        self.git("config", "user.name", "Fixture")
        self.term = "synthetic-private-node"
        self.terms = self.root / ".git" / "terms"
        self.terms.write_text(self.term + "\n")
        (self.root / "readme").write_text("192.0.2.10 [2001:db8::1] https://example.net\n")
        self.git("add", "readme")
        self.git("commit", "-qm", "Initial fixture")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root).decode().strip()

    def check(self, *args, expect=0):
        result = subprocess.run([CHECK, "--terms-file", self.terms, *args], cwd=self.root,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, expect, result.stdout + result.stderr)
        self.assertNotIn(self.term, (result.stdout + result.stderr).lower())
        return result.stdout

    def test_index_reads_staged_bytes_and_symlink_targets_and_redacts_paths(self):
        self.check("--staged")
        target = self.term.upper()
        os.symlink(target, self.root / "link")
        path = self.root / (target + ".txt")
        path.write_text("ghp_" + "A" * 36)
        self.git("add", ".")
        path.write_text("later working copy")
        output = self.check("--staged", expect=1)
        self.assertIn('"link":1 private-term', output)
        self.assertIn("<redacted-", output)
        self.assertIn("credential", output)
        self.assertNotIn("A" * 36, output)
        self.check("--ref", "HEAD")

    def test_network_and_device_findings(self):
        path = self.root / "record"
        path.write_text("\n".join(["http://10." + "21.2.3:443", "[fe80" + "::1234%eth0]",
                                   "00:" + "42:" * 4 + "ff", "node." + "lan",
                                   "ssid=" + "fictional", "/Users/" + "fixture/work",
                                   "-----BEGIN " + "PRIVATE KEY-----",
                                   "https://sample:" + "examplepass@example.net"]))
        self.git("add", "record")
        out = self.check("--staged", expect=1)
        for n, label in enumerate(["internal-address", "internal-address", "hardware-address",
                                   "local-dns", "peer-record", "account-path", "key-material",
                                   "url-password"], 1):
            self.assertIn(f'"record":{n} {label}', out)

    def test_incoming_subjects_trees_refs_and_binary(self):
        base = self.git("rev-parse", "HEAD")
        p = self.root / "picture"
        p.write_bytes(b"image\0")
        self.git("add", "picture")
        self.git("commit", "-qm", self.term.upper())
        self.git("rm", "-q", "picture")
        self.git("commit", "-qm", "Remove fixture")
        self.check("--ref", "HEAD")
        out = self.check("--ref", "HEAD", "--base", base, expect=1)
        self.assertIn("unreviewed-binary", out)
        self.assertIn("<commit subject>", out)
        self.git("branch", self.term)
        self.assertIn("<ref>", self.check("--ref", self.term, expect=1))


if __name__ == "__main__":
    unittest.main()
