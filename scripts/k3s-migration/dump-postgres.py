#!/usr/bin/env python3
"""Dump every connectable PostgreSQL database in the four CNPG pods and Harbor.

Read-only against the source cluster. Archive files and globals contain secrets;
write only to a private directory outside Git, preferably on a separate disk.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path


SOURCES = (
    ("keycloak", "postgres-1", "postgres", False),
    ("rallly", "postgres-1", "postgres", False),
    ("timeseries-api", "postgres-1", "postgres", False),
    ("waterlog", "postgres-1", "postgres", False),
    ("harbor", "harbor-database-0", "database", True),
)


def command(context, namespace, pod, container, harbor, *args):
    base = ["kubectl", "--context", context, "exec", "-n", namespace, pod, "-c", container, "--"]
    if harbor:
        # The Harbor pod provides POSTGRES_PASSWORD; never expose it in argv,
        # local shell history, logs or the generated inventory.
        return base + ["sh", "-ec", 'export PGPASSWORD="${POSTGRES_PASSWORD:?}"; exec "$@"', "sh", *args]
    return base + list(args)


def capture(args):
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout.strip()


def write_stream(args, path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as output:
            subprocess.run(args, stdout=output, check=True)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-context", required=True)
    parser.add_argument("--output-dir", required=True, type=Path, help="New private directory outside Git")
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error("output directory already exists; refusing to overwrite a backup")

    # Fail early if the source context is wrong. Never run this against k3s.
    node = capture(["kubectl", "--context", args.source_context, "get", "nodes", "-o", "jsonpath={.items[0].metadata.name}"])
    if node != "jaysdesktop" or args.source_context != "microk8s":
        parser.error(f"expected the MicroK8s context and jaysdesktop, got {args.source_context}/{node}")

    installed = sorted(
        (int(path.name), path / "bin" / "pg_restore")
        for path in Path("/usr/lib/postgresql").iterdir()
        if path.name.isdigit() and (path / "bin" / "pg_restore").is_file()
    )
    if not installed:
        parser.error("install a recent local pg_restore to validate the entire archive")
    restore_major, restore_binary = installed[-1]
    args.output_dir.mkdir(mode=0o700, parents=True)
    marker = args.output_dir / "INCOMPLETE"
    marker.write_text("Do not use this backup until manifest.json exists and this marker is gone.\n")
    manifest = []
    for namespace, pod, container, harbor in SOURCES:
        prefix = (args.source_context, namespace, pod, container, harbor)
        version = capture(command(*prefix, "pg_dump", "--version"))
        source_major = int(re.search(r"PostgreSQL\) (\d+)", version).group(1))
        if restore_major < source_major:
            raise ValueError(f"Local pg_restore {restore_major} is older than {namespace} pg_dump {source_major}")
        names = capture(command(
            *prefix, "psql", "-X", "-U", "postgres", "-d", "postgres", "-Atqc",
            "SELECT datname FROM pg_database WHERE datallowconn AND NOT datistemplate ORDER BY 1",
        )).splitlines()
        if not names or any(not re.fullmatch(r"[A-Za-z0-9_]+", name) for name in names):
            raise ValueError(f"Unexpected or missing database names in {namespace}: {names!r}")

        globals_file = args.output_dir / f"{namespace}-globals.sql"
        globals_hash = write_stream(command(*prefix, "pg_dumpall", "-U", "postgres", "--globals-only"), globals_file)
        archives = []
        for name in names:
            filename = f"{namespace}-{name}.dump"
            path = args.output_dir / filename
            digest = write_stream(command(*prefix, "pg_dump", "-U", "postgres", "-d", name, "-Fc"), path)
            # Local validation avoids a second long Kubernetes exec stream.
            # Decode the full archive, not just its table of contents. This
            # still does NOT prove SQL restoration into a fresh database.
            subprocess.run([str(restore_binary), "--file=/dev/null", str(path)], check=True)
            archives.append({"database": name, "file": filename, "sha256": digest, "bytes": path.stat().st_size})
            print(f"{namespace}/{name}: {path.stat().st_size} bytes ({version})", flush=True)
        manifest.append({
            "namespace": namespace, "pod": pod, "version": version, "databases": archives,
            "globals": globals_file.name, "globalsSha256": globals_hash,
        })

    (args.output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    marker.unlink()
    print(f"Backed up {sum(len(item['databases']) for item in manifest)} databases to {args.output_dir}")


if __name__ == "__main__":
    main()
