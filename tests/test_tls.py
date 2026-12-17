"""The platform CA merge: trust antivirus and corporate TLS interception roots."""
from __future__ import annotations

import os
import ssl
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import certifi

from bigcode.connections import tls


def first_pem_block() -> str:
    text = Path(certifi.where()).read_text(encoding="utf-8")
    start = text.index("-----BEGIN CERTIFICATE-----")
    end = text.index("-----END CERTIFICATE-----", start) + len("-----END CERTIFICATE-----")
    return text[start:end] + "\n"


class SystemCaTests(unittest.TestCase):
    def test_platform_store_is_only_read_on_windows(self) -> None:
        pem = tls.system_ca_pem()
        if sys.platform == "win32":
            self.assertIn("-----BEGIN CERTIFICATE-----", pem)
        else:
            self.assertEqual(pem, "")

    def test_an_explicit_bundle_wins(self) -> None:
        with patch.dict(os.environ, {"SSL_CERT_FILE": "sentinel.pem"}):
            self.assertIsNone(tls.configure_system_ca_bundle(Path("unused")))
            self.assertEqual(os.environ["SSL_CERT_FILE"], "sentinel.pem")

    def test_opt_out(self) -> None:
        with patch.dict(os.environ, {"BIGCODE_SYSTEM_CAS": "0"}, clear=False):
            self.assertIsNone(tls.configure_system_ca_bundle(Path("unused")))

    def test_the_bundle_merges_certifi_with_the_platform_roots(self) -> None:
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        extra = first_pem_block()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SSL_CERT_FILE", None)
            with patch.object(tls, "system_ca_pem", return_value=extra):
                bundle = tls.configure_system_ca_bundle(home)

            self.assertEqual(bundle, str(home / tls.BUNDLE_NAME))
            text = Path(bundle).read_text(encoding="utf-8")
            self.assertIn(Path(certifi.where()).read_text(encoding="utf-8").strip()[:200], text)
            self.assertTrue(text.rstrip().endswith(extra.strip()))
            self.assertEqual(os.environ["SSL_CERT_FILE"], bundle)
            ssl.create_default_context(cafile=bundle)
