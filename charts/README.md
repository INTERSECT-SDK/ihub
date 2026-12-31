# iHub Helm Chart

This GitHub Pages site hosts the iHub Helm chart published from the
[ihub repository](https://github.com/INTERSECT-SDK/ihub).

## Usage

[Helm](https://helm.sh/) must be installed first.

```bash
helm repo add intersect-ihub https://intersect-sdk.github.io/ihub
helm repo update
helm search repo intersect-ihub
```

## What it deploys

- iHub services: server, ui, marketplace, docs, mcp, and JupyterHub, which
  starts each user's notebook server as a pod with KubeSpawner.
- Stores, each a single-replica StatefulSet that can be turned off in favour of
  an existing service: PostgreSQL, Redis, and RustFS (S3-compatible project
  file storage).
- Optionally, routing for every iHub path: Ingresses for ingress-nginx
  (`ingress`), or a Gateway API `HTTPRoute` attached to an existing Gateway
  (`httpRoute`).

It does not deploy Keycloak, the INTERSECT message broker, or the campaign
orchestrator. Those come from the
[INTERSECT umbrella chart](https://github.com/INTERSECT-SDK/helm-charts) or
another existing install; point iHub at them with `auth.oauth`, `broker` and
`orchestrator`.

Every volume is ReadWriteOnce, including each user's notebook home directory,
so no ReadWriteMany storage is needed.

## Install

Create a Secret with the keys listed in
[values-umbrella-existing-secret.yaml](https://github.com/INTERSECT-SDK/ihub/blob/main/charts/ihub/examples/values-umbrella-existing-secret.yaml),
copy that file, set your URLs and service names, then:

```bash
helm install ihub intersect-ihub/ihub \
  --namespace ihub \
  --create-namespace \
  -f my-values.yaml
```

For a local development cluster, start from
[values-dev-bypass.yaml](https://github.com/INTERSECT-SDK/ihub/blob/main/charts/ihub/examples/values-dev-bypass.yaml)
instead. See
[values.yaml](https://github.com/INTERSECT-SDK/ihub/blob/main/charts/ihub/values.yaml)
for every setting.

## Upgrade

```bash
helm upgrade ihub intersect-ihub/ihub --namespace ihub -f my-values.yaml
```

The server and JupyterHub each run as one pod that is replaced on upgrade, so
expect a short outage.

## Uninstall

```bash
helm uninstall ihub --namespace ihub
```

Uninstalling keeps the PersistentVolumeClaims of the stores and each user's
notebook home directory. Delete them explicitly if you want the data gone.
