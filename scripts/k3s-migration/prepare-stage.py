#!/usr/bin/env python3
"""Render the controlled k3s bootstrap manifests from the migration branch.

Requires PyYAML. Creates a new directory outside Git; does not contact a
cluster or export any Secrets. Do not apply root-sync-suspended.yaml until
after databases are restored and the prepared Git revision is on main.
"""

import argparse
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
DATABASES = {
    "keycloak": "keycloak", "rallly": "rallly",
    "timeseries-api": "timeseries_api", "waterlog": "waterlog",
}
HARBOR_WRITERS = ("nginx", "portal", "core", "jobservice", "registry", "trivy", "exporter")


def load(path):
    return [doc for doc in yaml.safe_load_all((ROOT / path).read_text()) if doc]


def write(path, documents):
    path.write_text(yaml.safe_dump_all(documents, sort_keys=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error("output directory exists; use a new path")

    harbor = load("flux/harbor/helmRelease.yaml")[0]
    assert harbor["spec"]["chart"]["spec"]["version"] == "1.19.4"
    for component in HARBOR_WRITERS:
        harbor["spec"]["values"].setdefault(component, {})["replicas"] = 0
    # Gateway API CRDs are not installed yet; no public route in stage 1.
    harbor["spec"]["values"]["expose"]["type"] = "clusterIP"

    cnpg_operator = load("flux/cloudnative-pg/helmRelease.yaml")[0]
    assert cnpg_operator["spec"]["chart"]["spec"]["version"] == "0.29.2"
    # Prometheus Operator CRDs are not installed in stage 1.
    cnpg_operator["spec"]["values"]["monitoring"]["podMonitorEnabled"] = False

    clusters = []
    for namespace, owner in DATABASES.items():
        documents = load(f"flux/{namespace}/cluster-postgres.yaml")
        cluster = next(doc for doc in documents if doc["kind"] == "Cluster")
        assert cluster["spec"]["bootstrap"]["initdb"]["owner"] == owner
        assert cluster["spec"]["bootstrap"]["initdb"]["secret"]["name"] == "postgres-app"
        clusters.append(cluster)

    sync = load("flux/flux-system/gotk-sync.yaml")
    root = next(doc for doc in sync if doc["kind"] == "Kustomization")
    assert root["spec"]["path"] == "./flux" and root["spec"]["prune"] is True
    root["spec"]["suspend"] = True
    root["spec"]["decryption"] = {"provider": "sops", "secretRef": {"name": "sops-gpg"}}

    args.output_dir.mkdir(mode=0o700, parents=True)
    write(args.output_dir / "harbor-stage.yaml", [harbor])
    write(args.output_dir / "cnpg-operator-stage.yaml", [cnpg_operator])
    write(args.output_dir / "cnpg-clusters.yaml", clusters)
    write(args.output_dir / "root-sync-suspended.yaml", sync)
    print(f"Prepared staged CNPG/Harbor releases, four DB clusters, suspended root sync: {args.output_dir}")


if __name__ == "__main__":
    main()
