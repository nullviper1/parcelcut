# Deployment and recovery

## One store or a small team

Use Python 3.12, SQLite 3.35 or later and the hash-locked runtime environment. Start with synthetic inputs. Keep the repository root as the working directory for the commands below.

```sh
python -m scripts.provision demo private/demo
docker compose build
docker compose run --rm api python -m app.server
docker compose up -d --wait
python -m scripts.ctl status --actor north-assistant
python -m scripts.ctl returns --actor north-returns
python -m scripts.ctl audit --actor north-auditor
python -m scripts.ctl metrics --actor north-auditor
```

Provisioning refuses to overwrite an existing directory. On Linux, give container UID 10001 read and directory traversal permission on the mounted **public** config directory and read permission on the public pin. For example, use `chmod 755 private/demo/config` and `chmod 644 private/demo/config/*.json private/demo/root.pub`. Never relax permissions on private keys. Compose mounts only the public roster, contracts, public pin, database location and the named SQLite volume. The bridge publishes port 8377 on the host's loopback interface. The service has no outbound integration calls. A Docker bridge permits egress by default. Apply host egress rules if your environment requires network isolation. Stop it with `docker compose down`, which preserves the named volume.

Try `python -m scripts.ctl retire --actor north-admin --disable north-assistant` only in a disposable store. This operation disables the member permanently for that deployment. Repeating the status request should return a refusal. Restart the service and check the metrics again. For an isolated local test, `python -m scripts.smoke` creates a temporary deployment and checks both stores automatically.

SQLite uses WAL and one pooled connection per service process. Run a single process on a local filesystem. Avoid network shares. The service serializes durable writes. Measure your own tail latency before choosing this profile.

## Merchant-controlled identities

- Generate each key where it will be used. `python -m scripts.provision keygen private/assistant.key` prints the public pin and writes a new owner-only 32-byte key. Keep the approval key on a separate machine. Secure file ACLs on Windows. Production operators should use their existing key-management and secret-delivery controls.
- Supply the approver with public member data only. The demo produces `private/demo/members.json` as a shape reference. Each member belongs to one store and role. Every store needs an admin. The approver must independently verify all member pins and review both the source contract and declared views.
- Run the migration comparison first. On approval, use `python -m scripts.provision approve --schema contracts/order.json --policy contracts/access.json --members private/demo/members.json --key private/demo/approver/offline.key --out private/reviewed` with the appropriate private paths. Distribute the public directory and pin separately. Keep approval keys, actor keys and database access in different security domains.
- For replacements, generate new role keys and a new roster. Never retain retired identities in a new roster. Provision a fresh database for a changed deployment fingerprint. Roll out with the procedure below. The initializer is an operator-only action. Do not rerun it to repair a damaged database.

## Shared PostgreSQL and Kubernetes

Use the application image from [Dockerfile](../Dockerfile), a pinned digest in your registry and the [Kubernetes resources](../deploy/cluster.yaml). Validate tenant placement, permitted egress, TLS, identity provider integration, rate limits, logging and backups with the customer's platform owner first. The manifest exposes only a ClusterIP. The service itself listens on plain HTTP inside the pod. Use a protected ingress or service mesh with authenticated encryption before any cross-host transfer. The disposable test uses kubectl port forwarding to loopback.

1. Choose a dedicated namespace. Apply resource quotas and membership restrictions. Pre-provision PostgreSQL with schema ownership for initialization and a restricted runtime account for normal queries. Use a mounted connection URL file beginning with `postgresql+psycopg://`. Require verified TLS with the customer's CA in a real network. Keep that file out of version control.
2. Create the `parcelcut-config` ConfigMap from the approved directory and `parcelcut-pin` from the verified `root.pub` file. Use the organization's secret controller to mount `parcelcut-database` with key `url`. The sample assumes a PostgreSQL pod labeled `app=pc-postgres` in the same namespace. Adapt the NetworkPolicy to the approved private database path. Require an enforcing CNI and confirm effective isolation separately. The example allows DNS and database egress and ingress from labeled integration pods.
3. Apply [env.yaml](../deploy/env.yaml) and [cluster.yaml](../deploy/cluster.yaml). Wait for the initialization job to complete. The two service replicas use the same ledger. For a restricted runtime role, run the Job separately first, replace its database secret with the lower-privilege URL, then roll the Deployment. The Job takes a PostgreSQL advisory lock. Each protected transaction checks the current deployment, locks the individual identity and consumes a matching grant atomically.
4. Check both pods, run synthetic approvals and verify a retirement across pods. Roll the service, check stored counts and verify readiness. Size the connection limit for up to eight connections per pod plus init, rollouts and operational headroom. The disruption budget permits one unavailable replica during voluntary disruption. Two pods on a single test node cannot prove availability across zones.

[The isolated integration script](../deploy/test-cluster.sh) creates a new kind cluster, uses its own kubeconfig and namespace, loads the image and runs a short-lived PostgreSQL instance. It verifies both pods and performs a rolling restart, then removes only the test cluster. [test-postgres.yaml](../deploy/test-postgres.yaml) uses temporary storage and a disposable database role. Never use it for a persistent customer installation. The cluster exercise tests restart behavior and shared state. It does not certify the network policy, database failover or a cloud provider.

## Startup, monitoring and incident response

Set `PC_CONFIG` to the signed public configuration directory, `PC_PIN` to the merchant approval pin file and `PC_DATABASE_FILE` to the file containing the database URL. Initialize a new database with `python -m app.server`. Serve locally with `python -m uvicorn app.server:factory --factory --host 127.0.0.1 --port 8377 --no-access-log --no-proxy-headers`. Keep HTTP bodies and authorization headers out of proxy and monitoring logs.

Read readiness, latency and 4xx/5xx counts from the platform. Collect per-store event counts through the signed metrics endpoint and forward the audit records to an access-controlled sink. Monitor changes in held decisions, unknown fields, refusals and rollout failures. The signed audit read returns the latest 100 events. High-volume sites should export ordered rows directly from the database with a read-only account. Track the last sequence per database deployment. Deduplicate by deployment and sequence. A spent or absent token cannot identify a verified tenant. Those refusals appear under `unknown` in the operator ledger, outside any tenant feed. Invalid JSON is rejected before ledger access.

The service stores member identifiers, approval fingerprints, hashes for temporary grants, event codes, risk and unknown-field counts. It does not store order contents. Challenge and grant cleanup runs on issuance for that member. Expired records cannot be used even before cleanup. Audit history requires customer-defined retention and capacity monitoring. Back up and protect it like any internal operational data. There is no automatic legal retention policy.

- **Held response**. Hand off to a person. Compare the approved contract and current integration. Never forward raw input as a fallback.
- **Authorization refusal**. Verify time synchronization, actor status and deployment revision. Start a fresh exchange for an allowed retry. Never replay a prior grant.
- **Storage or readiness failure**. Stop routing requests. Check deployment fingerprint, mounted pin, schema version, lock contention, disk and connectivity. No order response may leave without a durable decision.
- **Recovery**. Back up SQLite through the SQLite backup API and PostgreSQL through an approved consistent backup mechanism. Restore to an isolated instance, reconcile the latest retirements and confirm the deployment fingerprint before use. Never serve a stale database with previously live keys. Rotate to a fresh roster and empty grant ledger after an uncertain restore. Keep the original evidence read-only for investigation.
- **Upgrade or rollback**. Use separate blue and green environments with distinct databases for contract or key changes. Keep the old deployment intact until validation. Reconcile retirements in both environments before routing, pause writes during the switch and verify protected calls in staging. If the new release fails, return to the last trusted image, matching approved configuration and current revocation state. If any are uncertain, keep the service closed. The automated tests check wrong-version refusal, SQLite restore, revision mismatch and retained retirement. A customer-managed database restore remains a site acceptance task.
- **Removal**. Withdraw access from the connector, retire its members, restore the prior approved route, stop the workload and remove the pilot credentials. Follow the customer's data handling and retention procedures for stored evidence.
