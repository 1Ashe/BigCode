"""Trust the platform certificate store alongside certifi.

Antivirus and corporate proxies (Kaspersky, Zscaler and similar) intercept TLS and
re-sign traffic with a root that is installed in the operating system's store but
not in certifi. Python's HTTP clients use certifi by default, so those connections
fail with ``SELF_SIGNED_CERT_IN_CHAIN``. Node's ``tls.getCACertificates("system")``
solves the same problem; this module does it for Python.

The bundle is written once per start under ``BIGCODE_HOME`` and pointed at through
``SSL_CERT_FILE``, which httpx honours. An explicit ``SSL_CERT_FILE`` always wins,
and ``BIGCODE_SYSTEM_CAS=0`` turns the merge off.
"""
from __future__ import annotations

import os
import ssl
import sys
from pathlib import Path

import certifi

BUNDLE_NAME = "ca-bundle.pem"


def system_ca_pem() -> str:
    """PEM blocks from the platform store, or an empty string where there is none."""
    if sys.platform != "win32" or not hasattr(ssl, "enum_certificates"):
        return ""
    blocks: list[str] = []
    seen: set[bytes] = set()
    for store in ("ROOT", "CA"):
        try:
            certificates = ssl.enum_certificates(store)
        except (OSError, NotImplementedError):
            continue
        for der, encoding, _trust in certificates:
            if encoding != "x509_asn" or der in seen:
                continue
            seen.add(der)
            try:
                blocks.append(ssl.DER_cert_to_PEM_cert(der))
            except ValueError:
                continue
    return "".join(blocks)


def configure_system_ca_bundle(home: Path) -> str | None:
    """Merge certifi with the platform roots and point ``SSL_CERT_FILE`` at the result.

    Returns the bundle path, or ``None`` when the caller already chose a bundle, the
    merge is disabled, or the platform has no store to merge.
    """
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("BIGCODE_SYSTEM_CAS", "1") == "0":
        return None
    extra = system_ca_pem()
    if not extra:
        return None
    bundle = home / BUNDLE_NAME
    base = Path(certifi.where()).read_text(encoding="utf-8")
    bundle.parent.mkdir(parents=True, exist_ok=True)
    bundle.write_text(base.rstrip() + "\n" + extra, encoding="utf-8")
    os.environ["SSL_CERT_FILE"] = str(bundle)
    return str(bundle)
