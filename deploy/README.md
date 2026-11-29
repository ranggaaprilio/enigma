# Deploying Enigma (Kubernetes)

Production topology (Epic 08, reshaped for a single team by Plan 13 step D3). The compose file
at the repo root stays the dev setup; this directory is what runs in a cluster.

**One API replica runs the work.** The API executes agent, command and verification runs itself;
there is no worker fleet, no KEDA, and no `RUN_EXECUTION_MODE` (`queue` fails startup). It is pinned to
`replicas: 1` with a `Recreate` strategy and no autoscaler, because its start-up sweep ends every
active run (`AGENTS.md` gotcha 17): a second live replica, even for the length of a rolling
update, would kill the first one's runs. The preview proxy and the frontend still scale.

```
deploy/k8s/
  base/                     every tier, environment-neutral (example.com hosts)
    config.yaml             ConfigMap enigma-config (non-secret settings)
    api.yaml                Deployment (1 replica, Recreate) + Service
    preview-proxy.yaml      Deployment + Service + HPA (CPU) + PDB
    frontend.yaml           Deployment (nginx static) + Service + PDB
    migrate-job.yaml        Job: alembic upgrade head (pre-deploy)
    ingress.yaml            ingress-nginx: app+API Ingress, separate preview Ingress; TLS, no affinity
    network-policies.yaml   default-deny + per-tier allow lists
  overlays/production/      namespace (Pod Security "restricted") + image pins
```

`backend/tests/test_deployment.py` guards the properties below; CI renders the overlay,
validates it with kubeconform, then builds and Trivy-scans both images.

## Cluster prerequisites

- Kubernetes ≥ 1.27, a CNI that enforces NetworkPolicy (Calico, Cilium, …), metrics-server.
- ingress-nginx in namespace `ingress-nginx`. The login rate limiter keys on the first
  `X-Forwarded-For` entry. Keep the controller's default `use-forwarded-headers: false`, so a
  client cannot spoof that entry. Also make the controller see **real client IPs**: set
  `externalTrafficPolicy: Local` on its LoadBalancer Service, or enable PROXY protocol on the
  cloud LB and in the controller. Otherwise every user shares the LB's IP and a handful of
  failed logins locks everyone out. Do **not** turn on `use-forwarded-headers` to "fix" this,
  because the entry then becomes client-controlled.
- Two TLS certificates (cert-manager): `enigma-tls` for the app and API hosts, and
  `enigma-preview-tls`, a wildcard for the preview domain.
- A **separate registrable domain for previews** (e.g. `enigma-preview.example.net`, never
  `*.preview.<your app domain>`). Preview pages are tenant code. On the app's own site, the
  `SameSite=Lax` session cookie would ride along on their requests to the API, so a preview
  could CSRF the API or hijack a visitor's terminal/agent WebSocket.
  `test_previews_are_cross_site_from_the_app` enforces this for the base hosts; keep it true
  when an overlay sets real ones.
- Managed **Postgres** (+ optional PgBouncer, epic 05) and **Redis**, outside the cluster.
- Prometheus in namespace `monitoring` if you scrape `/metrics` (bearer `METRICS_TOKEN`): the
  API and proxy on their HTTP ports. Optionally an
  OpenTelemetry Collector there too (`OTEL_EXPORTER_OTLP_ENDPOINT`, port 4318); see Epic 09.

## Secrets

Nothing secret is in git or in an image layer. Provide these through your secret store
(External Secrets, Sealed Secrets, or `kubectl create secret generic`):

| Secret | Key | Used by |
|---|---|---|
| `enigma-secrets` | `DATABASE_URL` | API, preview proxy (`postgresql+asyncpg://…`, may be PgBouncer) |
| | `MIGRATION_DATABASE_URL` | migrate Job: **direct** Postgres, never PgBouncer |
| | `REDIS_URL` | API |
| | `AUTH_SECRET_KEY` | all (≥ 32 chars; the proxy verifies what the API signs) |
| | `WORKSPACE_ENV_ENCRYPTION_KEY` | all (Fernet; changing it orphans stored credentials) |
| | `METRICS_TOKEN` | all (required outside `local`) |
| | `DAYTONA_API_KEY` | API, preview proxy |
| | `OPENSANDBOX_API_KEY`, `OPENSANDBOX_EXECD_TOKEN_KEY` | API, preview proxy; only with `overlays/opensandbox-external` |
| | `OPENAI_API_KEY`, `OPENHANDS_LLM_API_KEY` | optional LLM fallbacks (DB settings win) |

The preview proxy mounts only the keys it reads; the API and the Job get `enigma-secrets`.

**OpenSandbox instead of Daytona (optional).** `overlays/opensandbox-external` layers on
production: sandboxes run on an OpenSandbox server on a dedicated VM outside the cluster, and one
NetworkPolicy opens egress to that host only. Replace its placeholders (server address, sandbox
image digest) and see `docs/self-host-opensandbox.md`, "Kubernetes". No daemon socket ever
reaches the cluster.

**Evidence screenshots (optional, not yet in the manifests).** Verification observations store a
PNG in an S3-compatible bucket (AWS S3, R2, ...). To enable them:
- Set `ARTIFACT_S3_BUCKET` (+ `ARTIFACT_S3_REGION`, and `ARTIFACT_S3_ENDPOINT_URL` for a
  non-AWS store) on the API. Without a bucket, screenshots are skipped with a reason.
- Add `ARTIFACT_S3_ACCESS_KEY_ID` / `ARTIFACT_S3_SECRET_ACCESS_KEY` to `enigma-secrets`, or use
  workload identity with empty keys.
- Allow egress from the API to the store in `network-policies.yaml`.

Keep the bucket private: images are served only through the authenticated API. Add a
lifecycle rule to expire `verification/` objects; rows are deleted with their run, objects are not.

## Release sequence

Every release is **migrate, then roll**. Old preview-proxy and frontend replicas share the
migrated schema with the new ones for the length of the rollout, and the old API keeps running on
it until it is replaced, so a migration must be an *expand* step (add nullable or defaulted
columns, tables, indexes). Drops, renames, type changes and `NOT NULL` tightening ship one
release later, once no deployed code reads the old shape, marked `# contract: <why>`.
`backend/tests/test_migration_safety.py` fails the build otherwise.

Build the images from the repo root. The frontend build **fails without** the API origin,
which Vite inlines into the bundle:

```bash
docker build -t <registry>/enigma-backend:<sha> backend
docker build -t <registry>/enigma-frontend:<sha> \
  --build-arg VITE_API_BASE_URL=https://api.<your-host> frontend
```

```bash
cd deploy/k8s/overlays/production
kustomize edit set image enigma-backend=<registry>/enigma-backend:<sha>
kustomize edit set image enigma-frontend=<registry>/enigma-frontend:<sha>

# 1. migrate: the namespace, config, migrate egress policy and Job carry
#    enigma/phase=pre-deploy; a Job is immutable, so delete the previous one first.
kubectl -n enigma delete job enigma-migrate --ignore-not-found
kubectl apply -k . -l enigma/phase=pre-deploy
kubectl -n enigma wait --for=condition=complete job/enigma-migrate --timeout=15m

# 2. roll everything else -- when no run is active (see "What a rollout looks like")
kubectl apply -k .
kubectl -n enigma rollout status deploy/enigma-api
kubectl -n enigma rollout status deploy/enigma-preview-proxy
kubectl -n enigma rollout status deploy/enigma-frontend
```

Argo CD / Flux: make the Job a `PreSync` hook (or an earlier sync wave) instead of step 1.

**Rollback**: `kubectl -n enigma rollout undo deploy/<name>`, or re-apply the previous image
tags. Leave the schema alone: an expand migration is compatible with the previous release by
construction.

## What a rollout looks like

- **API**: `Recreate`, so **the API is unavailable for the length of the restart**. On SIGTERM
  the old pod answers `/ready` with 503 for `SHUTDOWN_DRAIN_DELAY_SECONDS` (10s), refuses new
  runs, then **waits up to `SHUTDOWN_RUN_GRACE_SECONDS=300` (five minutes) for active runs and
  ends the rest as `interrupted_by_restart`**; `terminationGracePeriodSeconds: 330` covers both.
  Only then does the new pod start; its start-up sweep ends anything still marked active.
  **Deploy when no run is active.** Clients reconnect and backfill from Postgres (epics 03/07).
  Liveness is `/live`, which checks nothing external, so a database blip never restarts the API
  (and ends its runs). Five minutes is one setting: raise it if you would rather wait longer
  than lose a finishing run, at the cost of that much downtime per deploy.
- **Preview proxy**: `maxUnavailable: 0`, `maxSurge: 1`; a new pod takes traffic only after
  `/ready` passes, then the old one drains the same way (no runs to wait for).
- **Frontend**: Vite fingerprints `/assets/*` (served `immutable`); `index.html` is `no-cache`,
  so a reload picks up the release. An asset 404 is never cached, so the brief window where a
  new `index.html` asks an old pod for a new asset heals on the next load. Behind a CDN, keep
  the previous release's assets reachable (e.g. upload `dist/` to object storage) to close it.

## Autoscaling knobs

| Tier | Signal | Bounds | Notes |
|---|---|---|---|
| API | — | exactly 1 | never autoscaled: see the top of this file. Scale it **up** (requests/limits), not out |
| Preview proxy | CPU 70% | 2–10 | switch to `preview_proxy_active_websockets` once a Prometheus adapter exists |

A fresh install starts the proxy at one pod until the HPA's first evaluation (seconds) raises it
to `minReplicas: 2`.

Size Postgres connections for the maxima with the default pools: `15 (API) + proxy_max × 5`. Or
put PgBouncer in front (`DB_PGBOUNCER=true`).

## Resilience checklist

- Two replicas minimum for the preview proxy and the frontend, spread across nodes,
  `PodDisruptionBudget` `maxUnavailable: 1`: losing any single pod leaves the tier serving. The
  API is one pod by design; losing it (node drain, OOM) is downtime plus the end of its active
  runs, which is why it gets the removed worker's resources (1Gi request, 2Gi limit).
- Every container: non-root, read-only root filesystem (writable `/tmp` emptyDir), all
  capabilities dropped, no privilege escalation, no service-account token. The namespace
  enforces Pod Security `restricted`.
- NetworkPolicy: default deny. API egress goes only to kube-dns, Postgres
  (5432/6432) and Redis (6379) on **private** addresses only, and **public** HTTPS (Daytona,
  LLM, GitHub). Private, CGNAT and
  link-local ranges are excluded, so the cluster API server and cloud metadata are unreachable.
  A self-hosted Daytona or LLM on a private IP needs an overlay rule. The proxy has no Redis;
  `/metrics` is open only to `app.kubernetes.io/name: prometheus` pods in `monitoring`. Every
  egress rule names its destinations. Narrow the Postgres/Redis `to:` from "any private
  address" to your providers' CIDRs in the overlay.
- Edge: two Ingresses. `enigma` (app + API) caps uploads at 12m and retries 502/503 on another
  pod. `enigma-preview` streams requests and responses, allows 100m bodies, and never retries a
  503 (that is the proxy's self-retrying "Waking preview…" page).
- Epic 09's load test proved a rolling deploy with a worker fleet. With one API replica a
  deploy is a short outage by design; deploy when idle.

## Upgrading a cluster that ran the worker fleet (before Plan 13 step D3)

`kubectl apply -k` does not delete objects that left the manifests. In this order:

1. **Wait until no run is active.** The new API's start-up sweep ends every active run,
   including runs an old worker is still executing.
2. Delete what this release removed, by name:

   ```bash
   kubectl -n enigma delete hpa enigma-api            # left in place it scales the API back to 2
   kubectl -n enigma delete pdb enigma-api
   kubectl -n enigma delete deploy enigma-worker
   kubectl -n enigma delete scaledobject enigma-worker
   kubectl -n enigma delete triggerauthentication enigma-worker-keda
   kubectl -n enigma delete networkpolicy enigma-worker
   kubectl -n enigma delete secret enigma-keda-postgres --ignore-not-found
   ```

3. Apply as in the release sequence above. KEDA itself can then be uninstalled if nothing else
   uses it.
