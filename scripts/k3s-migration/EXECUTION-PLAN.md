# MicroK8s → k3s: operator execution plan

**Status: cutover completed; observation and deferred cleanup remain.** This
document records the procedure and checkpoints, not an instruction to repeat
the migration. Never point an unqualified `kubectl` at the current context:
it may still default to MicroK8s. Do not uninstall or reset either cluster
during the observation period.

## Cutover result (2026-12-06)

- MicroK8s was stopped and disabled at boot; k3s is running and enabled.
  The operator completed the final incremental rsync to `/dev/sda1` after
  MicroK8s stopped. The final logical dumps, volume inventory and bootstrap
  Secrets are in `/media/jay/Backup/k3s-migration-20261206/cutover-20261206T195220Z/`.
- All 20 reusable PVCs bound to their exact old PV names and host paths.
  Four CNPG databases and Harbor's registry database were restored to five
  **new** PVs; all old PostgreSQL directories were preserved. Application
  Secret authentication, database table ownership and table counts passed.
- The root Flux Kustomization and nested Kustomizations are Ready. All desired
  Deployments/StatefulSets are Ready, all PVCs Bound, the Envoy Gateway is
  Programmed, the wildcard TLS Certificate is Ready and the Metrics API is
  Available. HTTPS and NodePort checks passed; the operator validated
  Vaultwarden and Keycloak logins. Plex's config and three media mounts were
  present and nonempty in its pod. Syncthing's host LAN endpoint returned 200
  from a k3s pod. A 404 from Waterlog's `/` route is not a pod failure.
- Three issues were corrected during cutover: Flux-managed explicit PVCs now
  set their old immutable `volumeName`; Envoy Gateway installs only its eight
  own CRDs because k3s manages Gateway API CRDs; and the repo's duplicate
  metrics-server HelmRelease is **suspended**. Its failed Helm release record
  remains. The k3s metrics-server Service selector was repaired and `kubectl
  top nodes` works. Do not uninstall the failed release casually: its resource
  names overlap k3s's bundled add-on.
- The public-IP updater set the Gateway target to the public IP. External-DNS
  initially tried a private Gateway status address and Cloudflare rejected
  it; after the annotation was set, DNS resolved and Waterlog recovered its
  Keycloak JWKS dependency. No MicroK8s uninstall or data deletion was done.

**Deferred:** observe application behavior, check Plex media in the UI, and
decide separately whether/how to remove the suspended metrics-server release
without deleting k3s-managed resources. Keep both the backup and MicroK8s
installation through the observation period. After k3s starts accepting new
writes, rollback is no longer a simple switch: preserve those writes and
reconcile the five newly restored databases and shared host paths first.

## Known state and validation

- Single node `jaysdesktop`, MicroK8s active, k3s stopped/disabled. The host's
  k3s config file is **not yet installed**. k3s and MicroK8s must not run
  concurrently: both need the node's kubelet port.
- 26 source PV/PVC pairs. Apply-ready inventory holds 20 non-PostgreSQL pairs;
  six old PostgreSQL pairs are explicitly excluded and their host directories
  remain untouched. Four Plex PVs refer to external host paths, not copies.
- `/dev/sda1` is mounted as ext4 at `/media/jay/Backup` (UUID
  `e2e7bf65-cf5c-4d9d-9e77-3006cf6039da`). Initial OpenEBS rsync completed
  in 7m28s. Ten PostgreSQL archives and five globals files are at
  `/media/jay/Backup/k3s-migration-20261206/postgres-prep` with verified SHA-256
  hashes. The operator also restored one backup file to a temporary directory
  and verified bytes, numeric owner/group, mode and size. The old cluster
  remains the source of truth until write freeze.
- PostgreSQL 17 Keycloak and PostgreSQL 18 Rallly, Timeseries API, Waterlog,
  Harbor dumps restored in disposable, network-isolated Docker containers.
  A second rehearsal restored as the *application owner*; all 100/38/2/10/49
  respective tables were owned by the expected user. This proves SQL restore
  compatibility, **not** application login or behavior under k3s.
- Flux generated components are **v2.8.8**; the local `flux` CLI is **v2.2.3**.
  Use `kubectl apply -f flux/flux-system/gotk-components.yaml` to install the
  matching controllers, **not** `flux install` or immediate GitHub bootstrap.
- Helm staging was rendered at the live versions: OpenEBS **4.6.2**, CNPG
  **0.29.2**, Harbor **1.19.4**. OpenEBS has no monitoring CRD dependency;
  the staged CNPG release disables PodMonitor until Prometheus is installed.
  Staged Harbor renders **zero** app deployment replicas, one database and
  one Redis StatefulSet, and **no HTTPRoute** (ClusterIP exposure). The
  production root Git Kustomization, by contrast, applies everything at once.
- The prepared root `./flux` was rendered offline (207 resources, excluding
  `.sops.yaml`) and its pinned charts and four CNPG bootstrap Secret references
  were checked. Staged manifests passed Kubernetes client-side parsing. This
  does not test a live k3s API, CRD registration, chart reconciliation or
  network access.

## Gate 0 — prepare while MicroK8s is serving

1. Keep all work on `prep/k3s-migration`; do **not** merge into `main` while
   MicroK8s's Flux follows `main`. Review, commit, and push the branch so the
   eventual cutover merge can be fast. Confirm origin access and that the Flux
   Git PAT is still usable. Record the intended commit SHA. Keep `main`
   unchanged until MicroK8s has stopped. The preparation branch was pushed;
   the remote `main` SHA remained unchanged at the last check.
2. Review the absent `/etc/rancher/k3s/config.yaml` and existing service flags,
   then, with sudo, install `scripts/k3s-migration/k3s-config.yaml` as
   `/etc/rancher/k3s/config.yaml` while k3s is stopped. Confirm k3s remains
   disabled. Verify `192.168.4.100` is reserved/stable and Syncthing listens
   on it; actual pod-to-host reachability is a post-start gate.
3. Save a *fresh* source inventory with `export-volumes.py` and save only the
   six necessary bootstrap Secrets with `export-bootstrap-secrets.py`, each to
   a **new private directory** outside Git. Earlier validated examples are
   under `/tmp/opencode/k3s-migration-inventory-20261206-logical` and
   `/media/jay/Backup/k3s-migration-20261206/bootstrap-secrets-prep`.
   `bootstrap-secrets.json` holds Flux Git/SOPS and four CNPG `postgres-app`
   Secrets; `harbor-database-DO-NOT-APPLY.json` is reference only. Keep Secret
   files mode 0600 and never print their contents.
4. Render staging manifests with `prepare-stage.py --output-dir NEW_DIR`,
   outside Git; review its Harbor 0-replica, CNPG operator and four Cluster
   manifests. The repo's CNPG Cluster specs now specify the old `postgres-app`
   Secret and app owner for initdb. Verify the four saved Secret usernames
   equal those owners. Test a selected OpenEBS file restore with numeric IDs
   (sudo required), and confirm Plex mount paths exist and are nonempty.
5. **Go/no-go:** the operator approves the maintenance window, external
   traffic/write freeze, sudo availability, Secret custody, Git publish plan,
   backup mount and rollback point. This has not been approved yet.

## Gate 1 — freeze writes and capture the last source state

Use explicit `--context microk8s` for every old-cluster operation. Save the
current replica counts and CronJob suspend states outside Git first so a
rollback can restore them. Suspend the **root and nested Flux Kustomizations**
and all HelmReleases, then suspend CronJobs. Scale external entry/proxy and all
applications writing either PVs or databases to zero: in particular Envoy
proxy, Harbor core/jobservice/registry/portal, Keycloak, Rallly, Timeseries
API, Waterlog, Home Assistant, Hermes, Mealie, Vaultwarden, Grafana, Plex,
Radicale, Prometheus and Harbor Redis/Trivy. Include any new writer found by
the fresh inventory. **Leave the CNPG operator and four `postgres-1` pods,
and Harbor `harbor-database-0`, running long enough to dump them.** Verify no
app pods or jobs still write; if the freeze cannot be demonstrated, stop here.

While the five DB pods still run and writes are frozen:

```sh
test "$(findmnt -rn -o SOURCE --target /media/jay/Backup)" = /dev/sda1
python3 scripts/k3s-migration/dump-postgres.py \
  --source-context microk8s \
  --output-dir /media/jay/Backup/k3s-migration-20261206/postgres-final-UNIQUE-TIMESTAMP
```

Confirm `manifest.json` exists and `INCOMPLETE` does not. Protect the final
dumps and record the exact directory and fresh volume inventory while the
MicroK8s API is still available. The final filesystem copy comes **after**
stopping MicroK8s, when no database or other pod can still write.

## Gate 2 — switch runtimes; no application traffic yet

Operator: `sudo microk8s stop`, confirm old kubelet/API and writers stopped.
Verify the backup mount again, then run the final incremental
`sudo rsync -aHAX --numeric-ids /var/openebs/local/
/media/jay/Backup/k3s-migration-20261206/openebs/` **without `--delete`**.
Only then `sudo systemctl start k3s`. Check `sudo k3s kubectl get nodes -o wide`
returns one Ready `jaysdesktop` with k3s kubelet version. Abort back to
MicroK8s if API, networking, disk mounts, node name or disabled add-ons fail.
Because k3s previously started on this machine, first inventory its existing
namespaces, Pods, PVs/PVCs, StorageClasses and HelmChart objects. If any
unexpected workload or claim already exists, **pause**: do not wipe the k3s
datastore or blindly apply manifests over it.

**All destination commands below use `sudo k3s kubectl` (or `sudo kubectl
--kubeconfig /etc/rancher/k3s/k3s.yaml`), never the default context.**

1. Apply `flux/flux-system/gotk-components.yaml` only. Do not apply
   `gotk-sync.yaml`, `root-sync-suspended.yaml` or `flux bootstrap github` yet.
   Create namespaces from `flux/{openebs,cloudnative-pg,harbor,keycloak,rallly,
   timeseries-api,waterlog,envoy-gateway}/namespace.yaml`. Apply the
   `bootstrap-secrets.json` from the protected backup path.
2. Apply the fresh inventory's **`pvs.json` then `pvcs.json`** (20 pairs) and
   verify every pair Bound to its intended old host path. **Never apply
   `database-*-DO-NOT-APPLY.json`**. None of the four external Plex directories
   may be created empty. All destination PV reclaim policies are Retain.
3. Apply `flux/openebs/{helmRepository,helmRelease}.yaml` and wait for its
   HelmRelease Ready and `openebs-hostpath` default StorageClass. Apply
   `flux/cloudnative-pg/{helmRepository,gitRepository,
   clusterImageCatalogs-kustomization}.yaml` and the generated
   `cnpg-operator-stage.yaml`. Wait for the CNPG operator, catalog
   Kustomization and required PostgreSQL major image catalog to be Ready.
4. Apply the four generated `cnpg-clusters.yaml` (not the source multi-document
   `cluster-postgres.yaml`, which also contains a PodMonitor). Wait for each
   Cluster healthy, with **new** `postgres-1` PVCs/PVs whose paths differ from
   all six preserved old DB directories. No app Deployments should exist.
5. Apply `flux/harbor/helmRepository.yaml` and generated
   `harbor-stage.yaml`, then verify all Harbor app Deployments have replicas
   **0**, `harbor-database-0` is Ready, its new PVC does not target an old
   database directory, and its current `registry` DB exists. If a chart
   unexpectedly starts a Harbor writer, stop before restoring.

## Gate 3 — restore and check the five databases

From the host, with an explicit final dump directory and the fresh source
inventory, run **only after manually inspecting these arguments**. A
mode-0600 user-owned copy of the k3s kubeconfig was prepared at the path below;
the script checks that it points to a single-node k3s cluster:

```sh
python3 scripts/k3s-migration/restore-postgres-k3s.py \
  --kubeconfig /tmp/opencode/k3s-kubeconfig-cutover \
  --backup-dir /media/jay/Backup/k3s-migration-20261206/postgres-final-UNIQUE-TIMESTAMP \
  --old-inventory /tmp/opencode/k3s-volumes-UNIQUE-TIMESTAMP/inventory.json \
  --execute
```

The script refuses MicroK8s, incomplete/changed archives, old DB PV paths,
unbound DB PVCs or live app Deployments. It restores four app databases as
their app owners and Harbor's `registry` as `postgres`, with clean/idempotent
single-transaction restores, then verifies table ownership and minimum table
counts. It does **not** apply `*-globals.sql` wholesale over operator-managed
roles. Verify CNPG `postgres-app` passwords can authenticate over the service
network and Harbor can use its freshly generated DB credential. The old data
directories remain intact for rollback. If any check fails, do not start apps.

## Gate 4 — make Git live and open applications

1. From the prepared, reviewed branch, merge to `main` and push **only after
   MicroK8s has stopped**. Check the remote `main` SHA matches the intended
   commit; do not push secrets or generated inventories. This ensures k3s
   Flux's `GitRepository` following `main` sees the k3s settings.
2. Apply `flux/envoy-gateway/{ociRepository,helmRelease}.yaml` after its
   namespace exists, and wait for the controller. k3s already manages the
   **standard** Gateway API CRDs. Envoy Gateway v1.10.0's bundled experimental
   Gateway API CRDs conflict with k3s's safe-upgrade admission policy: render
   the separate `gateway-crds-helm` v1.10.0 chart with
   `crds.gatewayAPI.enabled=false,crds.envoyGateway.enabled=true`, apply only
   its eight Envoy-specific CRDs, and keep `crds.enabled=false` on the main
   gateway HelmRelease. Do **not** delete k3s's safe-upgrade policy or replace
   its provider-managed Gateway API CRDs. This stages the controller, **not**
   the public Gateway/routes from the root.
3. Apply generated `root-sync-suspended.yaml` (GitRepository plus root
   Kustomization with `spec.suspend: true` and SOPS decryption). Confirm Git
   source Ready at the intended main revision; confirm Kustomization remains
   suspended. Check its Git token and `sops-gpg` Secret before resume.
4. Resume the root Kustomization by patching `spec.suspend: false`. It will
   reconcile all repo resources, including full Harbor replicas/routes, the
   production CNPG monitoring setting, Prometheus CRDs, Envoy Gateway objects
   and application pods. Watch Flux resources and Pods for reconciliation or
   dependency errors. The chart versions are pinned to the versions tested.
5. Before reopening external traffic, verify app logins and actual records in
   Keycloak, Rallly, Timeseries API, Waterlog, Harbor, Vaultwarden and the
   remaining PV-backed services. Confirm there are no empty replacement PVCs
   for the 20 reused volumes. Check Syncthing from a k3s pod to
   `192.168.4.100:8384`, Envoy NodePorts 31080/31443, Mosquitto 31883 and
   Plex/USB mounts. Only then reopen traffic and observe for a while.

## Rollback and remaining uncertainty

Before any writes reach k3s, stop k3s **completely** and restart the intact
MicroK8s services if any gate fails. Boot settings were switched during the
cutover: an approved rollback would require disabling/stopping k3s and
re-enabling/starting the MicroK8s snap, in that order. Restore old cluster
replica/suspend settings from the captured state. Do not remove either cluster
or delete PVs.
After reopening traffic, writes to reused host paths and the new DBs make
rollback a data reconciliation exercise; stop writes and preserve both sets
before deciding. This plan has deliberately **not** tested k3s startup,
OpenEBS/Helm reconciliation or actual app connectivity, since doing so on the
same node would interrupt MicroK8s. A passing render and isolated restore is
not a guarantee of a sub-hour outage.
