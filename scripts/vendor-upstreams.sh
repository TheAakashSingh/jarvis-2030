#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# These revisions match docs/UPSTREAM_LOCK.md. The workflow checks out the
# submodules first; this script converts each pinned checkout into ordinary
# tracked files (a vendored snapshot), preserving upstream licence files.
declare -A PINS=(
  ["upstream/desktop/erictechpro-jarvis"]="af7465f849d64f9bfffef4519e50ca0d4670e23e"
  ["upstream/agents/openhands-sdk"]="cf8158bc25f5552c50ad131a5f0ce2dbc297789b"
  ["upstream/browser/browser-use"]="456ff150afb8fd09fc32db1a0d4d64bd85c505cd"
  ["upstream/orchestration/langgraph"]="3e3dbd42c5329dd404669ccd923c005c814bee3a"
  ["upstream/protocols/mcp-python-sdk"]="77001c96f9507be0f4d009b83210a384a5e08bda"
  ["upstream/voice/openwakeword"]="368c03716d1e92591906a84949bc477f3a834455"
  ["upstream/voice/faster-whisper"]="6cb639e70786aea42b9233006ae60eaf07190bdb"
)

if [[ ! -f .gitmodules ]]; then
  echo "Expected .gitmodules. Run this from a fresh checkout of the submodule-based main branch." >&2
  exit 1
fi

for path in "${!PINS[@]}"; do
  if [[ ! -d "$path" ]]; then
    echo "Missing submodule checkout: $path. Checkout with submodules enabled." >&2
    exit 1
  fi
  actual="$(git -C "$path" rev-parse HEAD)"
  expected="${PINS[$path]}"
  if [[ "$actual" != "$expected" ]]; then
    echo "Pinned revision mismatch at $path: expected $expected, got $actual" >&2
    exit 1
  fi
  if ! find "$path" -maxdepth 1 -type f \( -iname 'LICENSE' -o -iname 'LICENSE.*' -o -iname 'COPYING*' \) | grep -q .; then
    echo "No top-level licence notice found in $path; refusing to vendor blindly." >&2
    exit 1
  fi
  if find "$path" -type f -size +95M -print -quit | grep -q .; then
    echo "A file over 95 MiB exists in $path. GitHub blocks ordinary Git files over 100 MB; use Git LFS or exclude that asset deliberately." >&2
    exit 1
  fi

  # Remove the gitlink from the index, then stage the checked-out files.
  git rm --cached -f -- "$path" >/dev/null
  rm -f "$path/.git"
  git add -f -- "$path"
  echo "Vendored $path @ $expected"
done

git rm --cached -f .gitmodules >/dev/null
rm .gitmodules

cat > VENDORED_UPSTREAMS.md <<'EOF'
# Vendored upstream source snapshots

The directories under `upstream/` are source snapshots copied from the exact
commits listed below. Each upstream's own licence and notice files are retained.
They are vendored source, not proof of runtime integration or production readiness.

| Component | Source | Commit | Licence |
|---|---|---|---|
| Optional desktop reference | https://github.com/EricTechPro/jarvis | af7465f849d64f9bfffef4519e50ca0d4670e23e | AGPL-3.0 |
| Coding agent SDK | https://github.com/OpenHands/software-agent-sdk | cf8158bc25f5552c50ad131a5f0ce2dbc297789b | MIT |
| Browser automation | https://github.com/browser-use/browser-use | 456ff150afb8fd09fc32db1a0d4d64bd85c505cd | MIT |
| Stateful orchestration | https://github.com/langchain-ai/langgraph | 3e3dbd42c5329dd404669ccd923c005c814bee3a | MIT |
| MCP Python SDK | https://github.com/modelcontextprotocol/python-sdk | 77001c96f9507be0f4d009b83210a384a5e08bda | MIT |
| Wake-word engine | https://github.com/dscripka/openWakeWord | 368c03716d1e92591906a84949bc477f3a834455 | Apache-2.0 |
| Speech-to-text | https://github.com/SYSTRAN/faster-whisper | 6cb639e70786aea42b9233006ae60eaf07190bdb | MIT |

**Important:** EricTechPro/Jarvis is AGPL-3.0 and remains in its own directory.
Do not assume directory separation removes AGPL obligations. Obtain legal review
before distributing a combined product. This repository's core remains under
its own licence; third-party components retain their respective licences.

Vendoring source does not wire it into JARVIS Core. Each component still needs
an adapter, dependency isolation, security review, contract tests and runtime
verification. Re-run the import workflow only after reviewing upstream changes
and licence notices.
EOF

git add VENDORED_UPSTREAMS.md
git add -A
