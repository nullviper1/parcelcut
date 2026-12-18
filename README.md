# Parcelcut

An order-status bot needs a number, a state and a date. The store API also returns the buyer's address, notes and billing details. Which fields will the bot see after the next release?

## An order from a different account

The order belongs to customer 42. A request for customer 41 gets no fields back, including otherwise shareable order details.

```text
Mismatched account binding expected 41 received 42
accepted False output None rules ['R2', 'R3', 'R4']
```

<details>
<summary>Reproduce this example</summary>

Run from the repository root with the development dependencies installed. This example uses synthetic data.

```bash
python - <<'PY'
from scripts.evaluate import source, compile_contract, project, load
case = load('fixtures/benchmark_data.json')[9]
order = case['order']
print(case['case'], 'expected', 41, 'received', order['customer_id'])
result = project(compile_contract(*source()), case['purpose'], 41, 9001, order, authorized=True)
print('accepted', result.accepted, 'output', result.data, 'rules', sorted(result.gaps))
PY
```

</details>

Parcelcut compiles a merchant's OpenAPI response and field policy into two closed views. It checks proposed changes in CI and enforces the approved view inside the merchant network.

[Install](#run-the-pilot) · [Python integration](docs/integration.md) · [Deployment](docs/runbook.md) · [Measured results](#results) · [Release files](https://github.com/nullviper1/parcelcut/releases/tag/v1.0.0)

![Order status returns three of 27 paths. A proposed change to show payment total is held for review.](docs/review.png)

## Run the pilot

Use a fresh Python 3.12 environment and SQLite 3.35 or later. Run from the repository root.

```sh
python -m pip install --require-hashes -r requirements.lock
python -m scripts.pilot --out reports/pilot
```

Open `reports/pilot/index.html`. Select **Returns** and compare the two line items with [the source order](fixtures/order.json). Open **Status view gains payment total**. The sample order still works. The proposed contract would disclose `/total` to the status workload. The release check holds it.

```sh
python -m scripts.check --current contracts --candidate reports/pilot/candidate --out reports/review
```

The command intentionally exits 1. Inspect `reports/review/changes.sarif`. A safe comparison using `--candidate contracts` in a new output directory exits 0 and writes an OpenAPI document plus two JSON Schemas. Use fresh output directories on each run.

This demonstration creates a disposable signed roster, starts a loopback FastAPI service, runs both tasks over HTTP and compares twelve revisions. It has no model calls, real orders or shop credentials. The [interactive page](https://github.com/nullviper1/parcelcut/releases/download/v1.0.0/parcelcut-review.html) works offline. [Mobile view](docs/mobile.png).

## What it checks

```mermaid
flowchart LR
    A[Order OpenAPI] --> C[Contract compiler]
    B[Data owner policy] --> C
    C --> D[CI comparison and SARIF]
    C --> E[Approved views]
    O[Offline approver] -->|signed roster and revision| R[Merchant service]
    E --> R
    V[Authenticated store backend] -->|signed request and order| R
    R -->|closed response| V
    V -->|only approved fields| S[Support assistant]
    R -->|decision metadata| L[(SQLite or PostgreSQL)]
```

- Compile scalar paths through explicit objects and arrays. Verify branch requiredness, type constraints and array bounds. Emit [consumer OpenAPI](schemas/consumer.json) and closed schemas for [order status](schemas/status.schema.json) and [returns](schemas/returns.schema.json).
- Bind a one-use signed challenge to the store, actor, approved revision, purpose and exact body. Check role retirement on each protected operation.
- Verify supplied customer and order IDs against the authorized record. Build the response from the selected leaves. Withhold it on incomplete evidence or a failed constraint. Record counts and reason codes without retaining the order.

| Rule | Decision | Points |
| --- | --- | ---: |
| R1 | Require approved identity, scope and revision | 25 |
| R2 | Match customer and order identifiers | 25 |
| R3 | Require all selected fields and array bounds | 20 |
| R4 | Check closed output, scalar constraints and dates | 20 |
| R5 | Count and omit unclassified fields | 10 |

The score sums missing or failed checks. R1–R4 are mandatory. R5 alone permits an otherwise valid response with the unclassified data omitted. A failed authorization transaction records a refusal with risk 100. Parsing errors receive no order and never reach the scoring engine.

## Results

On **12 synthetic schema and policy changes**, reviewing the full contract held all eight incompatible revisions and accepted all four compatible revisions. A comparison that validated a single saved order against the candidate source and checked the existing static mappings missed seven of the eight. The sample did not exercise every changed field or policy. A broader, carefully maintained contract suite can close this gap.

| Experiment | Result |
| --- | --- |
| [20 labeled orders](fixtures/benchmark_data.json) | 12 holds, 8 releases, 0 false positives, 0 false negatives |
| [Projection benchmark](examples/metrics.json) | Precision 1.00, recall 1.00, F1 1.00, p95 0.1158 ms over 1,000 calls |
| Approved response bodies | 654 bytes from 4,728 bytes of compact input across eight permitted cases |
| [Migration comparison](examples/migrations.json) | 8 holds, 4 passes, no disagreement with the authored labels |

A positive prediction means hold for review. The evaluator counts each label once, then times 50 passes over pre-parsed orders. The fixtures are deterministic regression checks. No estimate of production accuracy, financial savings or breach prevention follows from them.

The separate [workload](examples/scale.json) cycles through 1, 10, 50 and 100 line items. Each group processes 100 synthetic orders. The local methods include parsing. Signed HTTP includes parsing, a challenge, an exchange, projection and durable audit. All groups produce the same approved values.

| Method | Workers | Orders/s | p95 ms |
| --- | ---: | ---: | ---: |
| Static nested mapping | 1 | 2,247.40 | 0.9231 |
| Compiled policy | 1 | 1,006.56 | 2.2603 |
| Signed HTTP and SQLite | 1 | 45.02 | 26.3139 |
| Signed HTTP and SQLite | 4 | 37.99 | 160.2311 |

These measurements used CPython 3.12.16 on Windows x64. The static mapping was faster. Use it when a single stable workflow already meets the review requirement. A separate offline, cached installation with uv took 6.332 seconds for setup and 16.737 seconds through the first full pilot report. Dependency downloads and client integration are excluded.

## Who would use it

A commerce integration team managing several stores can keep the order policy under version control and show a data owner exactly which output would change. [Gorgias describes a California retailer's order-status workload](https://www.gorgias.com/customers/caitlyn-minimalist). [Zendesk documents Papier's UK and US support expansion](https://www.zendesk.com/in/customer/papier/). [Parloa describes OBI's order tracking plans in Germany](https://www.parloa.com/customers/obi/). These are examples of the work involved. None is represented as a Parcelcut customer.

[WordPress field selection](https://developer.wordpress.org/rest-api/using-the-rest-api/global-parameters/), [Intercom connector transformations](https://www.intercom.com/help/en/articles/9916497-how-to-set-up-data-connectors) and [Kong response transformations](https://developer.konghq.com/plugins/response-transformer-advanced/) already handle field filtering. Parcelcut is useful when teams also need a common, reviewable contract across different adapters, a migration decision and evidence tied to the approved revision. See [the original design and acceptance criteria](docs/proposal.md).

## Trust and limits

| Failure | Control | Residual risk |
| --- | --- | --- |
| A store adds private metadata | Select approved scalar leaves, reject broad paths and close output objects | Sensitive values in an approved field still require upstream controls |
| A consumer loses a required field | Iterate every selected path and every array element | Input profile supports a bounded OpenAPI subset |
| Customer or store mismatch | Verify signed scope and compare owner and order IDs | The authenticated backend must supply truthful session and order data |
| Stale identity or duplicate delivery | Single-use nonces and grants with transactional retirement | Requires synchronized clocks and a trusted database |
| Failed rollout | Pin site metadata and preserve the old deployment for rollback | Customer teams must reconcile retirements before routing |
| Data copied to observability systems | Keep order contents out of application audit and access logs | Customer proxies and tracing still require configuration |

This is a merchant-hosted reference deployment. The sample uses synthetic WooCommerce-shaped records and a local merchant adapter. It has no live store integration, payment operations, guest lookup or legal compliance certification. Remote deployment requires verified transport, customer identity integration, retention policy and site-specific availability tests. Read the [operations guide](docs/runbook.md) before using any customer data.

## Verify the release

```sh
python -m pip install --require-hashes -r requirements-dev.lock
python -m pytest -q
python scripts/evaluate.py
python -m scripts.scale --count 100
python -m scripts.validate
python -m scripts.smoke
ruff check .
ruff format --check .
bandit -q -r app engine parcelcut_sdk scripts
```

[CI](https://github.com/nullviper1/parcelcut/actions/workflows/ci.yml) verifies the Python SDK, schemas, PostgreSQL concurrency, Compose restart and two Kubernetes replicas. Dependency locks contain hashes. CI checks the downloaded kind binary and OASIS SARIF schema. The base images use version tags. Pin the approved image digests in a customer registry before rollout.

[MIT license](LICENSE) · [Notices](NOTICE.md)
