#!/usr/bin/env python3
"""Back up only the credentials needed for the staged bootstrap (private output).

This reads MicroK8s and writes Kubernetes Secret data to disk. Never commit,
print, or send the output; the destination must be a protected directory.
"""

import argparse
import json
import os
import subprocess
from pathlib import Path


NAMES = (
    ("flux-system", "flux-system"), ("flux-system", "sops-gpg"),
    ("keycloak", "postgres-app"), ("rallly", "postgres-app"),
    ("timeseries-api", "postgres-app"), ("waterlog", "postgres-app"),
)


def secret(context, namespace, name):
    result = subprocess.run(
        ["kubectl", "--context", context, "get", "secret", "-n", namespace, name, "-o", "json"],
        check=True, capture_output=True, text=True,
    )
    source = json.loads(result.stdout)
    return {
        "apiVersion": "v1", "kind": "Secret", "metadata": {"name": name, "namespace": namespace},
        "type": source["type"], "data": source["data"],
    }


def write(path, data):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as output:
        json.dump({"apiVersion": "v1", "kind": "List", "items": data}, output, indent=2)
        output.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-context", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.source_context != "microk8s" or args.output_dir.exists():
        parser.error("use the microk8s context and a NEW private output directory")
    selected = [secret(args.source_context, namespace, name) for namespace, name in NAMES]
    harbor = secret(args.source_context, "harbor", "harbor-database")
    args.output_dir.mkdir(mode=0o700, parents=True)
    write(args.output_dir / "bootstrap-secrets.json", selected)
    write(args.output_dir / "harbor-database-DO-NOT-APPLY.json", [harbor])
    print(f"Saved {len(selected)} bootstrap Secrets and one Harbor reference Secret to private files")


if __name__ == "__main__":
    main()
