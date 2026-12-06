This contains the FluxCD configuration for the local Kubernetes cluster.

# Storage

OpenEBS provisions local volumes. Keep backups of persistent application data and check each volume's reclaim policy before changing or deleting claims.

New dynamically provisioned volumes default to `Delete`. For important volumes, patch the reclaim policy to `Retain` after creation.

# Secrets

Secrets are encrypted with SOPS and committed to the git repository. To do this, create a normal k8s secret, and then run:

```sh
sops --encrypt --in-place secret.yaml
```
