This contains the FluxCD configuration for the local Kubernetes cluster.

# Host access

The Syncthing passthrough endpoint uses the host's LAN address `192.168.4.100` rather than MicroK8s's host-access address. Keep the LAN address stable and verify connectivity from a pod after migration.

# Storage

OpenEBS provisions local volumes under `/var/openebs/local/`. Existing Plex volumes refer directly to other host paths and should not be copied into the OpenEBS backup. The migration runbook is in `../scripts/k3s-migration/README.md`.

New dynamically provisioned volumes default to `Delete`. For important volumes, patch the reclaim policy to `Retain` after creation.

# Secrets

Secrets are encrypted with SOPS and committed to the git repository. To do this, create a normal k8s secret, and then run:

```sh
sops --encrypt --in-place secret.yaml
```
