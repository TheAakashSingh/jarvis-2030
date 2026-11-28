#!/usr/bin/env python3
"""Create a development CA, a core server certificate and a worker identity.

  python scripts/dev_pki.py ./data/pki worker-eu-1 --region eu

Prints the exact JSON to POST to /v1/remote/workers (admin) and the environment for the core.
Development only: use your own PKI in production and keep the CA key offline.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services/core-api/src"))

from jarvis_core.envelopes import public_key_b64  # noqa: E402
from jarvis_core.pki import DevCA  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory")
    parser.add_argument("worker_id")
    parser.add_argument("--region", default="local")
    parser.add_argument("--days", type=float, default=1, help="worker certificate lifetime")
    args = parser.parse_args()

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    ca = DevCA(args.directory)
    server = ca.issue_server()
    worker = ca.issue_worker(args.worker_id, days=args.days)
    signing = Ed25519PrivateKey.generate()
    key_path = Path(args.directory) / f"{args.worker_id}.signing.key"
    key_path.write_bytes(signing.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    key_path.chmod(0o600)
    print("# core environment")
    print(f"JARVIS_REMOTE_WORKERS_ENABLED=true\nJARVIS_REMOTE_TLS_CERT={server.cert_path}")
    print(f"JARVIS_REMOTE_TLS_KEY={server.key_path}\nJARVIS_REMOTE_CLIENT_CA={ca.cert_path}")
    print("# POST this to /v1/remote/workers with the admin token")
    print(json.dumps({"worker_id": args.worker_id, "region": args.region,
                      "cert_sha256": worker.fingerprint, "public_key": public_key_b64(signing)}))
    print(f"# worker files: {worker.cert_path} {worker.key_path} {key_path}")


if __name__ == "__main__":
    main()
