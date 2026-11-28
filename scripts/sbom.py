#!/usr/bin/env python3
"""Write a CycloneDX 1.5 JSON SBOM of the installed Python environment (no extra tooling).

  sbom.py OUTPUT.json
"""
import json
import sys
import uuid
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path


def build() -> dict[str, object]:
    components = []
    for dist in sorted(metadata.distributions(), key=lambda d: (d.metadata["Name"] or "").lower()):
        name, version = dist.metadata["Name"], dist.version
        if not name:
            continue
        component: dict[str, object] = {
            "type": "library", "name": name, "version": version,
            "purl": f"pkg:pypi/{name.lower().replace('_', '-')}@{version}",
            "bom-ref": f"{name.lower()}=={version}",
        }
        license_name = dist.metadata.get("License-Expression") or dist.metadata.get("License")
        if license_name and len(license_name) < 100:
            component["licenses"] = [{"license": {"name": license_name}}]
        components.append(component)
    return {
        "bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
        "serialNumber": f"urn:uuid:{uuid.uuid4()}",
        "metadata": {
            "timestamp": datetime.now(UTC).isoformat(),
            "tools": [{"name": "jarvis-2030 scripts/sbom.py"}],
            "component": {"type": "application", "name": "jarvis-2030",
                          "version": metadata.version("jarvis-2030")
                          if "jarvis-2030" in {d.metadata["Name"] for d in
                                               metadata.distributions()} else "dev"},
        },
        "components": components,
    }


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "sbom.cdx.json")
    document = build()
    out.write_text(json.dumps(document, indent=1), encoding="utf-8")
    print(f"wrote {out} with {len(document['components'])} components")  # type: ignore[arg-type]
