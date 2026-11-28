#!/usr/bin/env python3
"""Build, checksum and sign a release; verify a signed release.

  release.py build  OUT_DIR --key ~/.ssh/jarvis_release   # needs a passing gate first
  release.py verify OUT_DIR --allowed-signers FILE        # anyone can run this

Artifacts: wheel, sbom.cdx.json, SHA256SUMS and SHA256SUMS.sig (OpenSSH signature, namespace
"jarvis-release"). See docs/RELEASE_CHECKLIST.md.
"""
import argparse
import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAMESPACE = "jarvis-release"
IDENTITY = "release@jarvis"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_sums(out: Path) -> Path:
    sums = out / "SHA256SUMS"
    names = sorted(p.name for p in out.iterdir()
                   if p.is_file() and not p.name.startswith("SHA256SUMS"))
    sums.write_text("".join(f"{sha256(out / n)}  {n}\n" for n in names), encoding="utf-8")
    return sums


def build(out: Path, key: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-w", str(out), str(ROOT)],
                   check=True, capture_output=True)
    subprocess.run([sys.executable, str(ROOT / "scripts/sbom.py"), str(out / "sbom.cdx.json")],
                   check=True)
    sums = write_sums(out)
    sig = Path(str(sums) + ".sig")
    sig.unlink(missing_ok=True)
    subprocess.run(["ssh-keygen", "-Y", "sign", "-f", key, "-n", NAMESPACE, str(sums)],
                   check=True, capture_output=True)
    print(f"signed release in {out}")


def verify(out: Path, allowed_signers: str) -> list[str]:
    problems: list[str] = []
    sums = out / "SHA256SUMS"
    sig = out / "SHA256SUMS.sig"
    if not sums.is_file() or not sig.is_file():
        return ["SHA256SUMS or its signature is missing"]
    check = subprocess.run(
        ["ssh-keygen", "-Y", "verify", "-f", allowed_signers, "-I", IDENTITY, "-n", NAMESPACE,
         "-s", str(sig)], input=sums.read_bytes(), capture_output=True, check=False)
    if check.returncode != 0:
        problems.append("signature does not verify")
    listed = set()
    for line in sums.read_text(encoding="utf-8").splitlines():
        digest, _, name = line.partition("  ")
        listed.add(name)
        path = out / name
        if "/" in name or not path.is_file():
            problems.append(f"missing or unsafe file: {name}")
        elif sha256(path) != digest:
            problems.append(f"hash mismatch: {name}")
    present = {p.name for p in out.iterdir() if p.is_file()}
    extra = present - listed - {"SHA256SUMS", "SHA256SUMS.sig"}
    problems += [f"unlisted file: {name}" for name in sorted(extra)]
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["build", "verify"])
    parser.add_argument("out")
    parser.add_argument("--key")
    parser.add_argument("--allowed-signers")
    args = parser.parse_args(argv)
    out = Path(args.out)
    if args.command == "build":
        if not args.key:
            parser.error("build needs --key")
        build(out, args.key)
        return 0
    if not args.allowed_signers:
        parser.error("verify needs --allowed-signers")
    problems = verify(out, args.allowed_signers)
    for problem in problems:
        print(f"FAIL: {problem}", file=sys.stderr)
    print("release verified" if not problems else "release NOT verified")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
