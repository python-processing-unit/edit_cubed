"""Tests for payload discovery, digests and the fetch tool."""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import unittest
from unittest import mock

from edit_cubed import payload


class PayloadNameTests(unittest.TestCase):
    def test_windows_x64(self):
        self.assertEqual(payload.payload_filename("nt", "AMD64"), "msedit-windows-x86_64.exe")
        self.assertEqual(payload.payload_filename("nt", "x86_64"), "msedit-windows-x86_64.exe")

    def test_linux_x64(self):
        with mock.patch.object(sys, "platform", "linux"):
            self.assertEqual(payload.payload_filename("posix", "x86_64"), "msedit-linux-x86_64")

    def test_unsupported_platforms(self):
        for os_name, machine in (("nt", "arm64"), ("nt", "x86"), ("posix", "arm64")):
            with self.subTest(os=os_name, machine=machine):
                with self.assertRaises(payload.PayloadError):
                    payload.payload_filename(os_name, machine)

    def test_darwin_is_unsupported(self):
        with mock.patch.object(sys, "platform", "darwin"):
            with self.assertRaises(payload.PayloadError):
                payload.payload_filename("posix", "x86_64")


class PayloadFileTests(unittest.TestCase):
    def test_payload_dir_points_at_repo_payload(self):
        d = payload.payload_dir()
        self.assertTrue(os.path.isdir(d), d)
        self.assertEqual(os.path.basename(d), "payload")

    def test_bundled_payloads_match_recorded_digests(self):
        for name, digest in payload.PAYLOAD_SHA256.items():
            with self.subTest(name=name):
                path = os.path.join(payload.payload_dir(), name)
                if not os.path.isfile(path):
                    self.skipTest(f"{name} not present in payload/")
                self.assertEqual(payload.payload_sha256(path), digest)

    def test_verify_payload_detects_modification(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "msedit-windows-x86_64.exe")
            with open(target, "wb") as f:
                f.write(b"not the real edit")
            with self.assertRaises(payload.PayloadError) as cm:
                payload.verify_payload(target)
            self.assertIn("unexpected digest", str(cm.exception))

    def test_verify_payload_accepts_matching_file(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "msedit-windows-x86_64.exe")
            data = b"pretend payload"
            with open(target, "wb") as f:
                f.write(data)
            with mock.patch.dict(payload.PAYLOAD_SHA256, {"msedit-windows-x86_64.exe": hashlib.sha256(data).hexdigest()}):
                self.assertEqual(payload.verify_payload(target), hashlib.sha256(data).hexdigest())

    def test_missing_payload_mentions_fetch_tool(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(payload, "payload_dir", return_value=d):
                with self.assertRaises(payload.PayloadError) as cm:
                    payload.payload_path()
                self.assertIn("fetch_payload", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
