#!/usr/bin/env python3
"""Restore final logical dumps to fresh k3s PostgreSQL volumes after stage 1.

Requires --execute, an explicit k3s kubeconfig, and a complete backup. No
application writers may be running. Never run against MicroK8s or old DB PVs.
"""

import argparse
import hashlib
import json
import os
import stat
import subprocess
from pathlib import Path


DATABASES = {
    "keycloak": ("postgres-1", "postgres", "keycloak", "keycloak", 100),
    "rallly": ("postgres-1", "postgres", "rallly", "rallly", 38),
    "timeseries-api": ("postgres-1", "postgres", "timeseries_api", "timeseries_api", 2),
    "waterlog": ("postgres-1", "postgres", "waterlog", "waterlog", 10),
    "harbor": ("harbor-database-0", "database", "registry", "postgres", 49),
}


def kubectl(kubeconfig, *args, **kwargs):
    return subprocess.run(["kubectl", "--kubeconfig", str(kubeconfig), *args], check=True, **kwargs)


def read_json(kubeconfig, *args):
    return json.loads(kubectl(kubeconfig, "get", *args, "-o", "json", capture_output=True, text=True).stdout)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kubeconfig", required=True, type=Path)
    parser.add_argument("--backup-dir", required=True, type=Path)
    parser.add_argument("--old-inventory", required=True, type=Path)
    parser.add_argument("--execute", action="store_true", help="Explicitly authorize k3s DB writes")
    args = parser.parse_args()
    if not args.execute:
        parser.error("refusing to write without --execute")
    kubeconfig = args.kubeconfig.resolve()
    allowed = {Path("/etc/rancher/k3s/k3s.yaml"), Path("/tmp/opencode/k3s-kubeconfig-cutover")}
    if kubeconfig not in allowed or stat.S_IMODE(kubeconfig.stat().st_mode) != 0o600:
        parser.error("requires the protected k3s kubeconfig (root original or mode-0600 cutover copy)")
    if kubeconfig.name == "k3s-kubeconfig-cutover" and kubeconfig.stat().st_uid != os.getuid():
        parser.error("cutover kubeconfig copy must be owned by the invoking user")
    root = args.backup_dir.resolve(strict=True)
    if (root / "INCOMPLETE").exists():
        parser.error("backup is incomplete")
    manifest = {item["namespace"]: item for item in json.loads((root / "manifest.json").read_text())}
    inventory = json.loads(args.old_inventory.read_text())
    old_paths = {item["path"] for item in inventory}
    old_db_paths = {item["path"] for item in inventory if item["migration"] == "logical-restore"}
    if set(manifest) != set(DATABASES) or len(old_db_paths) != 6 or len(inventory) != 26:
        parser.error("expected five PostgreSQL servers and six preserved old DB paths")

    nodes = read_json(args.kubeconfig, "nodes")["items"]
    if len(nodes) != 1 or "+k3s" not in nodes[0]["status"]["nodeInfo"]["kubeletVersion"]:
        parser.error("kubeconfig does not point at the single-node k3s cluster")

    for namespace, (pod, container, dbname, owner, minimum_tables) in DATABASES.items():
        record = manifest[namespace]
        archive = next(item for item in record["databases"] if item["database"] == dbname)
        path = root / archive["file"]
        if path.stat().st_size != archive["bytes"] or sha256(path) != archive["sha256"]:
            raise ValueError(f"Archive changed or incomplete: {path}")
        claim = "database-data-harbor-database-0" if namespace == "harbor" else "postgres-1"
        pvc = read_json(args.kubeconfig, "pvc", "-n", namespace, claim)
        if pvc["status"]["phase"] != "Bound":
            raise ValueError(f"{namespace}/{claim} is not Bound")
        pv = read_json(args.kubeconfig, "pv", pvc["spec"]["volumeName"])
        new_path = pv["spec"].get("local", pv["spec"].get("hostPath", {})).get("path")
        if not new_path or new_path in old_paths:
            raise ValueError(f"{namespace}/{claim} points at old or missing DB data: {new_path}")
        deployments = read_json(args.kubeconfig, "deployments", "-n", namespace)["items"]
        if any(item["spec"].get("replicas", 1) > 0 for item in deployments):
            raise ValueError(f"{namespace} has running application deployments; freeze them first")

        cmd = ["exec", "-i", "-n", namespace, pod, "-c", container, "--"]
        restore = ["pg_restore", "--clean", "--if-exists", "--exit-on-error",
                   "--single-transaction", "--no-owner", "--no-acl", "--role", owner,
                   "--dbname", dbname]
        check = ["psql", "-X", "-U", "postgres", "-d", dbname, "-Atqc",
                 "SELECT count(*) FILTER (WHERE tableowner='" + owner + "'), count(*) "
                 "FROM pg_catalog.pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema')"]
        if namespace == "harbor":
            shell = ["sh", "-ec", 'export PGPASSWORD="${POSTGRES_PASSWORD:?}"; exec "$@"', "sh"]
            restore, check = shell + restore, shell + check
        print(f"Restoring {namespace}/{dbname} to new PV {pv['metadata']['name']}", flush=True)
        with path.open("rb") as stream:
            kubectl(args.kubeconfig, *cmd, *restore, stdin=stream, stdout=subprocess.DEVNULL)
        result = kubectl(args.kubeconfig, *cmd[:1], "-n", namespace, pod, "-c", container, "--", *check,
                         capture_output=True, text=True)
        owned, total = map(int, result.stdout.strip().split("|"))
        if owned != total or total < minimum_tables:
            raise ValueError(f"{namespace}: owner {owner} has {owned}/{total} tables; expected at least {minimum_tables}")
        print(f"  Verified {owned} tables owned by {owner}", flush=True)


if __name__ == "__main__":
    main()
