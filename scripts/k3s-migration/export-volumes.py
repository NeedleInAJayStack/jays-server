#!/usr/bin/env python3
"""Export bound host-local PVs/PVCs for a reviewed, offline cluster migration.

Read-only against Kubernetes. The output contains no Secrets, but does expose
host paths and namespace/claim names; keep it outside the Git repository.
"""

import argparse
import json
import subprocess
from pathlib import Path


def get_items(context, resource):
    result = subprocess.run(
        ["kubectl", "--context", context, "get", resource, "-A", "-o", "json"],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)["items"]


def export(pvs, pvcs):
    claims = {(pvc["metadata"]["namespace"], pvc["metadata"]["name"]): pvc for pvc in pvcs}
    bound = {pvc["spec"].get("volumeName") for pvc in pvcs if pvc["status"]["phase"] == "Bound"}
    if any(pvc["status"]["phase"] != "Bound" for pvc in pvcs):
        raise ValueError("Some source PVCs are not Bound; review them before export")

    pv_output, pvc_output, db_pvs, db_pvcs, inventory = [], [], [], [], []
    for pv in sorted(pvs, key=lambda item: item["metadata"]["name"]):
        name = pv["metadata"]["name"]
        if pv["status"]["phase"] != "Bound" or name not in bound:
            raise ValueError(f"PV {name} is not bound to a listed PVC; review separately")
        spec = pv["spec"].copy()
        ref = spec["claimRef"]
        key = (ref["namespace"], ref["name"])
        if key not in claims or claims[key]["spec"].get("volumeName") != name:
            raise ValueError(f"PV {name} does not match its claim {key}")
        path = spec.get("local", spec.get("hostPath", {})).get("path")
        if not path or spec.get("storageClassName") != "openebs-hostpath":
            raise ValueError(f"PV {name} is not an expected OpenEBS/hostPath volume")
        if not (path.startswith("/var/openebs/local/") or path in {
            "/var/lib/plexmediaserver", "/home/jay/Audio", "/home/jay/Image", "/home/jay/Video"
        }):
            raise ValueError(f"Unexpected path for PV {name}: {path}")

        # Old UID/resourceVersion is invalid in the destination cluster. Both
        # sides explicitly pre-bind by name, before Flux or Helm can create PVCs.
        spec["claimRef"] = {"namespace": key[0], "name": key[1]}
        spec["persistentVolumeReclaimPolicy"] = "Retain"
        pvc = claims[key]
        pv_manifest = {"apiVersion": "v1", "kind": "PersistentVolume", "metadata": {"name": name}, "spec": spec}
        pvc_manifest = {
            "apiVersion": "v1",
            "kind": "PersistentVolumeClaim",
            "metadata": {"namespace": key[0], "name": key[1]},
            "spec": pvc["spec"],
        }
        logical_restore = (
            (key[0] in {"keycloak", "rallly", "timeseries-api", "waterlog"} and key[1] == "postgres-1")
            or (key[0] == "harbor" and key[1].startswith("database-data-"))
        )
        (db_pvs if logical_restore else pv_output).append(pv_manifest)
        (db_pvcs if logical_restore else pvc_output).append(pvc_manifest)
        inventory.append({
            "namespace": key[0], "claim": key[1], "pv": name, "path": path,
            "sourceReclaimPolicy": pv["spec"]["persistentVolumeReclaimPolicy"],
            "migration": "logical-restore" if logical_restore else "reuse-host-path",
        })

    if len(pvc_output) + len(db_pvcs) != len(pvcs):
        raise ValueError("Not every source PVC was mapped to a PV")
    return pv_output, pvc_output, db_pvs, db_pvcs, inventory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-context", required=True, help="Explicit MicroK8s kubectl context")
    parser.add_argument("--output-dir", required=True, type=Path, help="New directory OUTSIDE the repository")
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error("output directory already exists; refusing to overwrite an inventory")
    pvs, pvcs, db_pvs, db_pvcs, inventory = export(get_items(args.source_context, "pv"), get_items(args.source_context, "pvc"))
    args.output_dir.mkdir(mode=0o700, parents=True)
    for filename, content in (
        ("pvs.json", {"apiVersion": "v1", "kind": "List", "items": pvs}),
        ("pvcs.json", {"apiVersion": "v1", "kind": "List", "items": pvcs}),
        ("database-pvs-DO-NOT-APPLY.json", {"apiVersion": "v1", "kind": "List", "items": db_pvs}),
        ("database-pvcs-DO-NOT-APPLY.json", {"apiVersion": "v1", "kind": "List", "items": db_pvcs}),
        ("inventory.json", inventory),
    ):
        (args.output_dir / filename).write_text(json.dumps(content, indent=2) + "\n")
    print(f"Prepared {len(pvs)} host-path PV/PVC pairs; held {len(db_pvs)} database pairs for logical restore in {args.output_dir}")


if __name__ == "__main__":
    main()
