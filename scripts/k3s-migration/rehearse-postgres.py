#!/usr/bin/env python3
"""Restore PostgreSQL migration archives in isolated, disposable Docker containers.

No Kubernetes writes. Each server's globals and databases get their own fresh
container, with networking disabled and no published ports or host mounts.
Only containers created by this script are removed (including their anonymous
volumes); source archives remain untouched.
"""

import argparse
import hashlib
import json
import subprocess
import time
import uuid
from pathlib import Path


def run(args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def hash_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup-dir", type=Path, required=True)
    args = parser.parse_args()
    root = args.backup_dir.resolve(strict=True)
    if (root / "INCOMPLETE").exists():
        parser.error("backup has an INCOMPLETE marker")
    manifest = json.loads((root / "manifest.json").read_text())
    owners = {
        "keycloak": "keycloak", "rallly": "rallly",
        "timeseries-api": "timeseries_api", "waterlog": "waterlog",
        "harbor": "postgres",
    }

    for source in manifest:
        namespace = source["namespace"]
        major = int(source["version"].split("PostgreSQL) ", 1)[1].split(".", 1)[0])
        if major not in (17, 18):
            raise ValueError(f"Unsupported test server major version: {major}")
        globals_file = root / source["globals"]
        if hash_file(globals_file) != source["globalsSha256"]:
            raise ValueError(f"Globals checksum mismatch for {namespace}")
        for database in source["databases"]:
            archive = root / database["file"]
            if archive.stat().st_size != database["bytes"] or hash_file(archive) != database["sha256"]:
                raise ValueError(f"Archive checksum/size mismatch for {namespace}/{database['database']}")

        name = "k3s-restore-test-" + uuid.uuid4().hex[:12]
        print(f"Restoring {namespace} in private postgres:{major} ({name})", flush=True)
        run([
            "docker", "run", "-d", "--rm", "--name", name, "--network", "none",
            "-e", "POSTGRES_HOST_AUTH_METHOD=trust", f"postgres:{major}",
        ], stdout=subprocess.DEVNULL)
        try:
            for _ in range(60):
                ready = subprocess.run(
                    ["docker", "exec", "-u", "postgres", name, "pg_isready", "-q"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                if ready.returncode == 0:
                    break
                time.sleep(1)
            else:
                raise TimeoutError(f"PostgreSQL did not become ready in {name}")

            # The initdb container already has postgres. Import every other
            # role and its attributes/password hash without logging SQL.
            sql = globals_file.read_text().replace("CREATE ROLE postgres;\n", "")
            run(
                ["docker", "exec", "-i", "-u", "postgres", name,
                 "psql", "-X", "-v", "ON_ERROR_STOP=1", "-d", "postgres"],
                input=sql.encode(), stdout=subprocess.DEVNULL,
            )
            for database in source["databases"]:
                dbname = database["database"]
                owner = owners[namespace] if dbname != "postgres" else "postgres"
                if dbname != "postgres":
                    run(
                        ["docker", "exec", "-u", "postgres", name,
                         "createdb", "-O", owner, dbname],
                        stdout=subprocess.DEVNULL,
                    )
                with (root / database["file"]).open("rb") as archive:
                    run(
                        ["docker", "exec", "-i", "-u", "postgres", name,
                         "pg_restore", "--exit-on-error", "--single-transaction",
                         "--no-owner", "--no-acl", "--role", owner, "--dbname", dbname],
                        stdin=archive, stdout=subprocess.DEVNULL,
                    )
                result = run(
                    ["docker", "exec", "-u", "postgres", name, "psql", "-X", "-At", "-U", owner,
                     "-d", dbname, "-c",
                     "SELECT count(*) FILTER (WHERE tableowner = current_user), count(*) "
                     "FROM pg_catalog.pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema')"],
                    capture_output=True, text=True,
                )
                owned, total = map(int, result.stdout.strip().split("|"))
                if owned != total:
                    raise ValueError(f"{namespace}/{dbname}: {owned}/{total} tables owned by {owner}")
                print(f"  {dbname}: restored, {owned} user tables owned by {owner}", flush=True)
        finally:
            run(["docker", "rm", "-f", "-v", name], stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
