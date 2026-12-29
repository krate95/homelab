# homelab

A bare-metal Kubernetes cluster running [Talos Linux](https://www.talos.dev/), managed entirely through GitOps with [Flux](https://fluxcd.io/). Everything in the cluster, from storage and ingress to certificates and apps, is declared in this repository and reconciled automatically.

![Talos](https://img.shields.io/badge/Talos-v1.14-orange)
![Kubernetes](https://img.shields.io/badge/Kubernetes-v1.37-326CE5?logo=kubernetes&logoColor=white)
![Flux](https://img.shields.io/badge/Flux-v2.9-5468FF?logo=flux&logoColor=white)
![SOPS](https://img.shields.io/badge/secrets-SOPS%20%2B%20age-informational)

## Purpose

This homelab has two goals:

1. **Self-host the applications I use every day, privately.** My Git forge, RSS reader, automations, search engine, DNS and location history run on hardware I own and are only meant to be reached from my home network or VPN.
2. **Above all, learn to run a cluster the way it's done in production.** The point isn't just to get apps running, but to operate them with near-enterprise practices: everything declared in git and reconciled automatically, no manual changes on the nodes, encrypted secrets, a highly available control plane, replicated storage with off-cluster backups, automated certificates, and explicit decisions about scheduling, priorities and security.

This repository is the single source of truth for the cluster, and also a record of that learning. The commit history shows how it grew, and the [design decisions](#design-decisions) section explains the problems I hit along the way and how I solved them.

## Highlights

- **Immutable OS**: Talos on three bare-metal nodes. No SSH and no package manager; the nodes are configured only through the Talos API.
- **GitOps end to end**: Flux reconciles the cluster from `main`, and Kustomizations are ordered with `dependsOn` so CRDs exist before the resources that use them.
- **No secrets or network details in git**: secrets are encrypted with SOPS/age. The domain, ACME email, IP ranges and NFS paths are injected at reconcile time from an encrypted `cluster-vars` Secret.
- **Replicated storage with off-cluster backups**: Longhorn keeps 2 replicas of every volume on different nodes and takes nightly backups to a NAS over NFS.
- **Automatic TLS and DNS**: cert-manager issues a wildcard Let's Encrypt certificate via Cloudflare DNS-01, and external-dns keeps the public record in sync with a dynamic home IP.
- **Verified kubelet TLS**: kubelets rotate CA-signed serving certificates (Talos `rotate-server-certificates`), so metrics-server runs without `--kubelet-insecure-tls`.
- **Validated before it merges**: every pull request and push to `main` renders each path Flux reconciles, with the same variable substitution, and checks it against the Kubernetes and CRD schemas.
- **Private by default**: every ingress, HTTP and TCP, is restricted to the LAN and the WireGuard VPN through Traefik allowlists.

## Hardware

| Node | Machine | CPU | RAM | Role / tier |
|---|---|---|---|---|
| `dalinar` | Dell OptiPlex 3080 Micro | Intel Core i5-10500T (6C/12T) | 24 GB | control plane + workloads, `performance=high` |
| `kaladin` | Lenovo ThinkCentre M920q | Intel Core i5-8500T (6C/6T) | 16 GB | control plane + workloads, `performance=medium` |
| `shallan` | Dell Wyse 5070 | Intel Pentium Silver J5005 (4C/4T) | 8 GB | control plane + light workloads, `performance=low` |

All three nodes are control-plane nodes that also run workloads, so the cluster has an HA etcd quorum without dedicated masters. Outside the cluster:

- **NAS** (openmediavault): NFS storage for backups and bulk data.
- **Proxmox VE** host.

## Architecture

```mermaid
flowchart TB
    gh[("GitHub repo<br/>krate95/homelab")]
    users["LAN and WireGuard clients"]
    cf["Cloudflare DNS"]
    nas[("NAS<br/>NFS")]

    subgraph cluster["Talos cluster: 3 bare-metal nodes"]
        flux["Flux<br/>SOPS decryption"]
        ingress["MetalLB + Traefik<br/>LAN/VPN allowlist"]
        dns["cert-manager + external-dns"]
        apps["Apps<br/>Forgejo, n8n, Miniflux, AdGuard, ..."]
        lh[("Longhorn<br/>2 replicas")]
        flux -- "reconcile" --> apps
        ingress --> apps
        apps --> lh
    end

    gh -- "pull" --> flux
    users -- "HTTPS / Git SSH" --> ingress
    dns -- "DNS-01 + public IP record" --> cf
    lh -- "nightly backup" --> nas
    apps -- "NFS volumes" --> nas
```

### Reconciliation order

Flux applies the cluster in layers. Each layer waits for the previous one to be healthy:

```
flux-system
└── cluster-vars            # encrypted Secret with domain, email, IP ranges, NFS paths
    └── infrastructure      # HelmReleases: Longhorn, MetalLB, Traefik, cert-manager, external-dns, NFS provisioner
        ├── metallb-config        # IPAddressPool, L2Advertisement
        ├── cert-manager-config   # ClusterIssuer (Let's Encrypt, Cloudflare DNS-01)
        ├── traefik-config        # wildcard Certificate, TLSStore, local-only middleware
        ├── longhorn-config       # backup target and recurring backup job
        ├── external-dns-config   # CronJob that publishes the current public IP
        ├── monitoring            # kube-prometheus-stack, blackbox-exporter (own layer: a failed upgrade doesn't block the apps)
        │   └── monitoring-config # NAS scrape, NFS probe, ServiceMonitors, alert rules
        └── apps/*
```

The `*-config` layers are split out because they use CRDs installed by the Helm charts. If they were applied in the same batch as the charts, the dry-run would fail before the CRDs existed.

## Stack

### Platform

| Component | Purpose |
|---|---|
| [Talos Linux](https://www.talos.dev/) | Immutable, API-driven Kubernetes OS |
| [Flux](https://fluxcd.io/) | GitOps reconciliation, Helm releases, SOPS decryption |
| [SOPS](https://github.com/getsops/sops) + [age](https://github.com/FiloSottile/age) | Encrypted secrets committed to git |
| [MetalLB](https://metallb.io/) | `LoadBalancer` IPs on bare metal (L2 mode) |
| [Traefik](https://traefik.io/) | Ingress controller as a DaemonSet with `externalTrafficPolicy: Local` to preserve client IPs |
| [cert-manager](https://cert-manager.io/) | Wildcard TLS certificate from Let's Encrypt |
| [cert-manager-webhook-ionos](https://github.com/fabmade/cert-manager-webhook-ionos) | DNS-01 solver for the legacy domain, whose zone is hosted on IONOS (temporary, during the move off Nginx Proxy Manager) |
| [external-dns](https://github.com/kubernetes-sigs/external-dns) | Cloudflare DNS records managed from the cluster |
| [Longhorn](https://longhorn.io/) | Replicated block storage with scheduled NFS backups |
| [metrics-server](https://github.com/kubernetes-sigs/metrics-server) | Resource metrics API for `kubectl top` and HPAs; verifies kubelet TLS instead of skipping it |
| [kubelet-serving-cert-approver](https://github.com/alex1989hu/kubelet-serving-cert-approver) | Approves kubelet serving-certificate CSRs so kubelets present CA-signed certificates |
| [Intel GPU device plugin](https://github.com/intel/intel-device-plugins-for-kubernetes) | Exposes the nodes' Intel iGPUs (loaded by the Talos `i915` extension) as `gpu.intel.com/i915`, shared by up to two containers, for hardware transcoding |
| [kube-prometheus-stack](https://github.com/prometheus-community/helm-charts/tree/main/charts/kube-prometheus-stack) | Prometheus, Alertmanager (alerts to Telegram), Grafana with dashboards from git, kube-state-metrics and node-exporter |
| [blackbox-exporter](https://github.com/prometheus/blackbox_exporter) | Probes the NAS's NFS server from inside the cluster |
| [Renovate](https://docs.renovatebot.com/) | Self-hosted, hourly CronJob that opens pull requests for new image, chart and tool versions |
| [nfs-subdir-external-provisioner](https://github.com/kubernetes-sigs/nfs-subdir-external-provisioner) | Dynamic NFS volumes on the NAS |

### Applications

| App | What it does |
|---|---|
| [AdGuard Home](https://adguard.com/adguard-home.html) | Network-wide DNS and ad blocking, exposed on a dedicated MetalLB IP; two replicas on different nodes and a PodDisruptionBudget, so updates and node reboots don't cut DNS |
| [Forgejo](https://forgejo.org/) + runner | Self-hosted Git forge with CI (Docker-in-Docker runner); Git over SSH through a Traefik TCP entrypoint; a daily CronJob mirrors every GitHub repo I star, in one organization per owner |
| [Homepage](https://gethomepage.dev/) | Dashboard with Kubernetes, Proxmox and openmediavault widgets |
| [n8n](https://n8n.io/) | Workflow automation, integrated with Miniflux |
| [Miniflux](https://miniflux.app/) | RSS reader |
| [SearXNG](https://docs.searxng.org/) | Private metasearch engine |
| [Dawarich](https://dawarich.app/) | Self-hosted location history, with PostGIS and a local Photon geocoder |
| [IT-Tools](https://it-tools.tech/) / [Omni-Tools](https://github.com/iib0011/omni-tools) | Developer utilities |
| [OpenSpeedTest](https://openspeedtest.com/) | LAN speed test |
| [iperf3](https://software.es.net/iperf/) | Raw TCP/UDP throughput tests on port 5201, exposed on its own MetalLB IP so Traefik stays out of the measurement |
| Libreta | Shared household finances; built by Forgejo CI and deployed by Flux image automation on every push to main |
| [Norish](https://github.com/norish-recipes/norish) | Recipe manager with URL imports through a headless browser; Postgres on Longhorn, uploaded photos on the NAS's ext4 export |
| [Immich](https://immich.app/) | Photo and video library with QuickSync transcoding on the Intel iGPU, and CPU machine learning (smart search, faces) on the high-tier node; Postgres on Longhorn, the library on the NAS's ext4 export |
| [Paperless-ngx](https://docs.paperless-ngx.com/) | Document manager with OCR (Spanish and English), running rootless; Postgres and the search index on Longhorn, documents and the import inbox on the NAS's ext4 export, plus a nightly `document_exporter` backup to the NAS |
| [Docker Registry](https://distribution.github.io/distribution/) | Private container image registry, stored on the NAS over NFS |
| [Minecraft](https://docker-minecraft-server.readthedocs.io/) (itzg) | Vanilla Java server on Longhorn, reached through a Traefik TCP entrypoint; a backup sidecar writes tarballs to the NAS every 6h |
| External services | Traefik ingress for services that run outside the cluster (Home Assistant, Jellyfin, the NAS UIs, ...), through selector-less Services and EndpointSlices; replaces Nginx Proxy Manager |

## Design decisions

### Secrets and environment-specific values

`.sops.yaml` encrypts any file under a `secrets/` directory with an age key that only exists on my workstation and in the cluster. Values that aren't secret but still shouldn't be public (base domain, ACME email, LAN/WireGuard/pod CIDRs, MetalLB range, NFS server and paths) live in `clusters/roshar/secrets/cluster-vars.yaml`. Each Flux Kustomization pulls them in with `postBuild.substituteFrom`, so manifests reference `${BASE_DOMAIN}` or `${NFS_SERVER_IP}` instead of hard-coded values.

### Dynamic public IP without committing it

The home connection has a dynamic IP. Instead of a static `DNSEndpoint` in git, a CronJob checks the public IP every 5 minutes and applies the `DNSEndpoint` itself. external-dns then syncs it to Cloudflare. Its ServiceAccount can only touch `DNSEndpoint` resources, and can only modify the one named `wildcard`.

### Private ingress, public certificates

All services use a real public domain with a valid wildcard certificate, but every ingress goes through a `local-only` Traefik middleware that only allows the LAN, the WireGuard VPN subnet and the pod CIDR. Git over SSH, which uses a raw TCP route instead of HTTP, has an equivalent `MiddlewareTCP` allowlist. Traefik runs with `externalTrafficPolicy: Local` so it sees the real client IP and can enforce the allowlist.

### Storage tiers

- **Longhorn** (`longhorn-rwo-retain`): 2 replicas on different nodes, `Retain` reclaim policy, best-effort data locality. It backs up every night at 02:00 to the NAS and keeps the last 7 backups. It used to keep 3 replicas, but on three nodes that put a replica of every volume on the thin client, and Longhorn only acknowledges a write once every replica has it, so every database write waited for the slowest node. Two replicas still survive a node failure. If two nodes fail at once, the nightly backup bounds the loss to a day.
- **Longhorn scratch** (`longhorn-scratch`): 1 replica, `Delete` reclaim policy, no backups, for data that is cheaper to rebuild than to protect, such as the CI runner's Docker cache.
- **NFS** for bulk data that doesn't need replication inside the cluster.
- **Static NFS volumes on ext4 for app data**: the NAS pools disks with mergerfs, and NFS file handles on a FUSE filesystem don't stay valid. On the mergerfs export, git's atomic renames (`config.lock` → `config`) failed with `ESTALE`, and Photon's OpenSearch index went stale until every search failed. So Forgejo, the registry, Norish, Paperless, Photon and the Minecraft backups keep their data in static PersistentVolumes on a plain ext4 export. Handles on mergerfs also break on every NAS reboot, because mergerfs restarts and forgets them, so only Longhorn's backup target stays there: it mounts the share for each backup instead of keeping it mounted. The `nfs-client` dynamic provisioner also uses the ext4 export, in its own folder.
- **No default StorageClass**: every PVC names `longhorn-rwo-retain`, `longhorn-scratch` or `nfs-client` on purpose, so a chart's database never ends up on NFS by accident.

### Scheduling on uneven hardware

The nodes are very different (from a thin client to a 6-core desktop), so they're labelled `homelab/performance=low|medium|high`. Workloads use preferred node affinity to land on a suitable tier. Lightweight platform services (MetalLB, cert-manager, external-dns, the NFS provisioner) and small tools prefer the thin client, databases and mid-sized apps prefer the M920q, and the heaviest workloads (Dawarich and its geocoder, SearXNG, the CI runner) prefer the i5-10500T. Three `PriorityClass`es (`homelab-critical`, `homelab-medium` by default, `homelab-low`) ensure DNS, ingress and storage survive resource pressure.

### Validating manifests before Flux sees them

Flux applies whatever lands on `main`, so a typo can block a layer and everything that depends on it. The `validate` workflow (`.github/workflows/validate.yaml`) runs `scripts/validate.sh` on every pull request and every push to `main`, and the script runs the same way locally. For each path that a Flux Kustomization points at, it:

1. runs `kustomize build`, which catches broken references and patches;
2. runs `flux envsubst --strict` with the placeholders in `scripts/ci-vars.env`, not the real `cluster-vars`, so a manifest that uses a variable nobody defined fails here instead of in the cluster;
3. validates the result with `kubeconform -strict` against the Kubernetes 1.37 schemas, plus the [CRDs-catalog](https://github.com/datreeio/CRDs-catalog) for HelmReleases, IngressRoutes, Certificates and the rest. Unknown fields fail, and so does a kind with no schema.

SOPS-encrypted documents are rendered but not schema-checked, because SOPS also encrypts their `kind` and `apiVersion`. CI never sees the age key.

### Dependency updates

Every image, chart and CI tool is pinned to an exact version, so nothing changes in the cluster without a commit. Renovate keeps those pins current: a CronJob in the cluster runs it every hour, and each new version arrives as a pull request that the `validate` workflow checks before it can be merged. `renovate.json` decides what it updates:

- Major updates wait until they are approved in the Dependency Dashboard issue.
- Major Postgres upgrades are never proposed, since they need `pg_upgrade` or a dump and restore, and Immich's Postgres image is left to Immich.
- Longhorn only supports upgrading one minor version at a time, so each minor gets its own pull request, and every one waits for approval.
- Libreta is left alone, because Flux image automation deploys its builds.
- Immich's server and machine-learning images, and Flux's components and CLI, are updated together.

Renovate signs in as a GitHub App installed only on this repository, not with a personal token. Open-source Renovate only accepts an installation token, which expires after an hour, so the CronJob mints one at the start of every run from the App's private key (`apps/renovate/github-app-token.mjs`, a SOPS secret).

### Monitoring

Prometheus keeps 15 days of metrics on a 20 GiB Longhorn volume with two replicas and no nightly backup, since losing the history isn't worth copying it to the NAS every night. Alertmanager sends warnings and critical alerts to Telegram; the bot token is a SOPS secret and the chat id lives in `cluster-vars`.

The NAS is monitored too, although it isn't part of the cluster. It runs Debian's `prometheus-node-exporter`, and the `smartmon` timer from `prometheus-node-exporter-collectors` adds SMART data through node-exporter's textfile collector, so one target covers CPU, memory, filesystems (including the mergerfs pool) and disk health. A blackbox probe checks from inside the cluster that NFS accepts connections. AdGuard Home has no Prometheus endpoint, so `adguard-exporter` reads each replica's API (with the admin login, since AdGuard has no read-only users) and feeds a Grafana dashboard, and a blackbox probe asks AdGuard's IP for a real DNS answer. Custom alerts cover AdGuard (DNS not answering, a replica down, filtering switched off), the NAS (down, NFS unreachable, filesystems full or read-only, SMART failures, bad sectors, hot disks, stale SMART data), Longhorn (degraded or faulted volumes, failed backups, nodes running out of space) and cert-manager (certificates that stopped renewing).

Talos binds kube-controller-manager and kube-scheduler to `127.0.0.1` and keeps etcd's metrics on localhost, so a machine-config patch (outside this repo) binds them to `0.0.0.0` and sets etcd's `listen-metrics-urls` to port 2381. The controller manager and scheduler serve self-signed certificates, so unlike the kubelet their TLS isn't verified. etcd runs as a Talos service rather than a pod, so there is no Service to monitor: a `ScrapeConfig` discovers the control-plane nodes from the Kubernetes API and scrapes each one's InternalIP, which keeps node IPs out of git. kube-proxy stays unscraped: its metrics address lives in a bootstrap manifest that only `talosctl upgrade-k8s` re-syncs.

### Hardening

Workloads run with `allowPrivilegeEscalation: false`, seccomp profiles and non-root users where the image allows it (for example, Forgejo rootless and Dawarich rootless). Service account tokens are only mounted when an app needs the Kubernetes API.

## Repository layout

```
.github/workflows/      # CI: manifest validation
renovate.json           # What Renovate updates, and how
scripts/                # validate.sh and its placeholder variables
clusters/roshar/        # Flux entrypoint: sync config and layer definitions
  flux-system/          # Flux components (generated by flux bootstrap)
  secrets/              # cluster-vars (SOPS)
infrastructure/         # Platform components (HelmRepository + HelmRelease)
  <component>/
  <component>-config/   # Resources that depend on the component's CRDs
apps/                   # One directory per application
  <app>/secrets/        # App secrets (SOPS)
```

## Bootstrapping

```sh
# 1. Load the age key into the cluster so Flux can decrypt secrets
kubectl create namespace flux-system
kubectl -n flux-system create secret generic sops-age \
  --from-file=age.agekey=./age.agekey

# 2. Bootstrap Flux against this repository
flux bootstrap github \
  --owner=krate95 --repository=homelab \
  --branch=main --path=clusters/roshar --personal \
  --components-extra=image-reflector-controller,image-automation-controller \
  --read-write-key
```

The image controllers and the read-write deploy key let Flux commit new image
tags back to this repository (see Libreta in `apps/libreta`).

Flux then installs everything else in dependency order.

## AI assistance

This repository was built with the help of AI tools. AI wrote the documentation (including this README), helped me troubleshoot problems along the way, and supported my decision-making by helping me research best practices and weigh trade-offs. I wrote the manifests myself, apart from small edits made by the AI, and I reviewed every change before it was committed.

## Roadmap

- [x] Monitoring stack (Prometheus, Grafana, alerting)
- [x] Scrape the control plane (kube-controller-manager, kube-scheduler, etcd)
- [ ] Network policies (requires moving the CNI from Flannel to Cilium)
- [x] Renovate for automated image and chart updates
- [x] CI that validates manifests (`kustomize build` + `kubeconform`) on every push
