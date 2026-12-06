# Single-node MicroK8s to k3s migration

**Background and backup instructions, not the operator checklist.** The
reviewed staged sequence is in [EXECUTION-PLAN.md](EXECUTION-PLAN.md). Do not
work through this file top-to-bottom and stop MicroK8s on the strength of the
isolated Docker restore alone. `k3s` should remain stopped and disabled until
the maintenance window. Do not remove MicroK8s afterwards until k3s has run
successfully for an observation period.

## Workflow

Use [EXECUTION-PLAN.md](EXECUTION-PLAN.md) for preparation, staged Flux/DB
restore, go/no-go checks and rollback. The Docker rehearsal now verifies
application-owned tables, but k3s itself and application logins remain
unverified until the maintenance window. Never enable the root Flux Git
Kustomization before the fresh database restores are checked.

## Current layout and prerequisites

- As of preparation, MicroK8s has **26 bound PV/PVC pairs**. 22 dynamic OpenEBS
  volumes have `spec.local.path` under `/var/openebs/local/`; four static Plex
  PVs refer to `/home/jay/{Audio,Image,Video}` and `/var/lib/plexmediaserver`.
  Do not copy the Plex external paths into the OpenEBS backup or replace them
  with newly provisioned empty directories. Check they are mounted and readable.
- Some Harbor and Prometheus PVs have `Delete` reclaim policies. The export
  tool sets **destination** PVs to `Retain`; do not delete any source PVC/PV.
- Existing `scripts/backup-kubernetes.sh` rsyncs live files with `--chown=jay:jay`.
  This is a useful secondary copy, **not** a consistent PostgreSQL backup or
  a direct restore preserving original file ownership. Use the logical dump
  procedure below for all five PostgreSQL servers. Vaultwarden's daily SQLite
  backup is separate; verify its freshness and restore it too.
- The data stays in its existing host directories during migration. Back up
  `/var/openebs/local/` to `/dev/sda1` (ext4, UUID
  `e2e7bf65-cf5c-4d9d-9e77-3006cf6039da`), mounted at
  `/media/jay/Backup`. Verify the mount before *each* copy so a missing disk
  cannot cause writes to the root filesystem. Preserve numeric ownership,
  ACLs, xattrs, and modes; the user runs this sudo command after obtaining a
  database-consistent backup:

  ```sh
  test "$(findmnt -rn -o SOURCE --target /media/jay/Backup)" = /dev/sda1 || exit 1
  sudo mkdir -p /media/jay/Backup/k3s-migration-20261206/openebs
  sudo rsync -aHAX --numeric-ids /var/openebs/local/ /media/jay/Backup/k3s-migration-20261206/openebs/
  ```

  Initial full copy completed successfully in **7m28s** (reported by the
  operator). The destination has 31 top-level directories, including older
  unbound data; keep them all. Our unprivileged shell cannot read every
  root-owned file to independently verify the full copy. Run the final
  incremental pass only after writers have stopped.

  Test restoring selected files (including ownership) from that disk. Do not
  use `--delete` on the only backup. Stop writers and run a final incremental
  pass at cutover; a live filesystem copy alone is not a database recovery plan.

## Prepare without disrupting MicroK8s

1. Export a **fresh** inventory outside Git, using the explicit source context:

   ```sh
   python3 scripts/k3s-migration/export-volumes.py \
     --source-context microk8s \
     --output-dir /tmp/opencode/k3s-volumes-YYYYMMDD
   ```

   Inspect `inventory.json`, `pvs.json`, and `pvcs.json`, including every path,
   claim, capacity, access mode, node affinity and storage class. The tool
   excludes **six PostgreSQL PV/PVC pairs** from the apply-ready lists: four
   CNPG and two Harbor database claims. Their old definitions are saved as
   `database-*-DO-NOT-APPLY.json` for reference only. Their old host directories
   must remain intact and backed up; new database volumes are provisioned for
   a logical restore. The tool refuses unknown paths, unbound volumes and
   mismatched pairs. Regenerate
   immediately before cutover if claims changed. Keep exports off the branch.
   Securely back up only the credentials/keys needed to bootstrap or preserve
   application identities: in particular `flux-system/flux-system`,
   `flux-system/sops-gpg`, CNPG app credentials, Harbor DB credentials, and
   manually provisioned TLS/integration Secrets. Inventory them by name and
   compare with SOPS-managed Secrets in Git; do not bulk-apply all old
   Secret objects to the new cluster.

2. Prepare `/etc/rancher/k3s/config.yaml` (with the user's sudo), avoiding
   k3s add-ons that compete with Envoy or provision empty `local-path` PVCs:

   ```yaml
   disable:
     - traefik
     - servicelb
     - local-storage
   ```

   Review any existing k3s config/flags before installing this file. Leave
   `k3s` **disabled and stopped** after configuration. Confirm the k3s node
   label `kubernetes.io/hostname=jaysdesktop` will match every exported PV's
   affinity; otherwise fix the node name or review and change all affinity
   expressions *before* applying the inventory. Ensure the `openebs-hostpath`
   StorageClass is installed by Flux/OpenEBS for future volumes, but pre-bound
   PVs/PVCs must point to the old paths before any application reconciles.

3. Create **logical PostgreSQL backups** in a private directory outside Git
   on the separate backup disk. Verify `/dev/sda1` is mounted first:

   ```sh
   test "$(findmnt -rn -o SOURCE --target /media/jay/Backup)" = /dev/sda1 || exit 1
   python3 scripts/k3s-migration/dump-postgres.py \
     --source-context microk8s \
     --output-dir /media/jay/Backup/k3s-migration-20261206/postgres-final-YYYYMMDD
   ```

   A preliminary complete set is already at
   `/media/jay/Backup/k3s-migration-20261206/postgres-prep` (verified against
   the SHA-256 manifest). The first attempt on the root disk was incomplete;
   use only the `postgres-prep` directory or a newer complete set.
   This dumps *every connectable database* and global roles from each of the
   four CNPG pods and Harbor, using their own PostgreSQL clients. The script
   validates the full archive locally with PostgreSQL 18 `pg_restore`, writes
   SHA-256 hashes and sizes to `manifest.json`, and leaves an `INCOMPLETE`
   marker on failure. Globals include role password hashes: protect this
   directory. A dump can be taken online, but take **fresh dumps after writes
   are frozen at cutover**; the old archive is only a rehearsal/backup. A
   successful archive decode does **not** prove it restores into a fresh DB.
   To repeat the isolated restore rehearsal without touching Kubernetes or
   exposing database ports:

   ```sh
   python3 scripts/k3s-migration/rehearse-postgres.py \
     --backup-dir /media/jay/Backup/k3s-migration-20261206/postgres-prep
   ```

   The rehearsal restored all five servers (10 databases) into temporary
   PostgreSQL 17/18 Docker containers with globals, schema, and data; the
   script reported 100 Keycloak, 38 Rallly, 2 Timeseries API, 10 Waterlog and
   49 Harbor user tables. A second run restored as the intended application
   owner and verified ownership of every user table. All archive restores
   succeeded; temporary containers and volumes were removed. This is **not**
   yet an in-cluster application recovery test. The script uses `--no-acl`
   when restoring data, so production roles, privileges and authentication
   must still be verified under k3s.
   Rehearse the final in-cluster restore with matching versions, credentials,
   extensions and actual application connectivity before switching traffic.
   CNPG 17 runs Keycloak; CNPG 18 runs Rallly, Timeseries API and Waterlog;
   Harbor has PostgreSQL 18. Do not apply old database PV/PVC manifests to a
   new CNPG `Cluster` with `bootstrap.initdb`. Retain the old directories for
   rollback, provision fresh claims and restore their logical dumps instead.
   For Harbor, only the current `registry` DB needs application restore, but
   both current and historical Harbor database PV paths must remain preserved.
   Also test recovery of Vaultwarden SQLite.

4. Verify the host LAN IP `192.168.4.100` is stable and Syncthing listens on
   it (`ss -ltn '( sport = :8384 )'`). The branch changes its endpoint to that
   IP. Test from an actual k3s pod during cutover: host-to-host connectivity is
   not sufficient. Keep the existing MicroK8s `10.0.1.1` endpoint on `main`
   until the cutover; do not merge this branch early.

5. Review the other host-bound configuration: Plex hostPorts and hostPath USB,
   Envoy NodePorts 31080/31443, Mosquitto 31883, and hardcoded node IPs in
   monitoring/Timeseries API. The branch changes Falco's socket to
   `/run/k3s/containerd/containerd.sock`. Ensure Git/Helm registries and SOPS
   keys are accessible; pre-pull large images if desired. Decide how to stage
   Flux: `flux bootstrap github` may reconcile immediately, so install Flux
   controllers **without enabling the root Git Kustomization**, restore the
   prerequisites, then enable reconciliation after verifying storage and DBs.

## Cutover and rollback

Follow [EXECUTION-PLAN.md](EXECUTION-PLAN.md) with the operator at each gate;
do not use the background preparation steps above as a cutover checklist.

**Rollback:** If recovery fails, pause external writes, stop all k3s workloads
and k3s, and only then restart MicroK8s. Its API objects and host files have
not been deleted. Data written on k3s after reopening traffic cannot be
automatically rolled back: reconcile it from the independent backup before
allowing both clusters to write. Do not uninstall either distribution or remove
PV paths during the migration or observation period.
