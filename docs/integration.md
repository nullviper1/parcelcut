# Connect a merchant backend

## One boundary, two tasks

A verified buyer requests order status. The store identifies the buyer from its existing authenticated session, authorizes access to the order and loads it inside the merchant network. The store calls Parcelcut with an approved workload identity. Only the projected response goes to the support provider. Keep the full order, signed challenges, credentials and audit calls out of the assistant's context.

The sample covers registered customers and a subset of the [WooCommerce v3 order response](https://developer.woocommerce.com/docs/apis/rest-api/v3/orders/). A client must map its own extensions, states and date conventions. An on-hold order is a store state. It is not proof of delivery. A returns view provides item facts and does not decide return eligibility. There are no refund or fulfillment operations.

## Connect with Python

Install the SDK wheel from the release into the merchant process. The four SDK modules depend on Pydantic, HTTPX and cryptography. The HTTP service runs separately. Give the workload its own key, the signed public roster and the independently trusted approval pin. Do not distribute the roster signing key.

```python
from parcelcut_sdk import connection, merchant
import httpx


def support_status(verified_customer_id, requested_order_id, authorized_order):
    with connection("http://127.0.0.1:8377") as http:
        caller = merchant(
            http,
            actor="north-assistant",
            config="private/demo/config",
            pin="private/demo/root.pub",
            private_key="private/demo/agents/north-assistant.key",
        )
        try:
            return caller.project(
                "status", verified_customer_id, requested_order_id, authorized_order
            )
        except (httpx.HTTPError, ValueError):
            return {"handoff": "manual_review"}
```

Use a long-lived client in a busy application. Configure an HTTPS endpoint and trusted certificate context outside loopback. The SDK disables environment proxy inheritance and redirects. Never supply a URL, principal, customer identifier, order source or approval pin from model output. The server trusts the merchant workload to authenticate the buyer and source the order. A mistaken or compromised caller that supplies matching fabricated values defeats this secondary check. Do not expose the raw service to an assistant or public browser.

## HTTP and signing

Use `application/json`, a maximum body size of 262,144 bytes and UTF-8 with unique keys. Objects may be nested 22 levels deep and may contain up to 24,000 values in total. Use safe integers and JSON strings for monetary values.

| Call | Authorization | Body and result |
| --- | --- | --- |
| GET /live | Internal | Process responsive |
| GET /ready | Internal | Schema, deployment pin and registry present |
| POST /v1/challenge | Registered workload and approved scope | [Intent](../schemas/intent.schema.json) to [challenge](../schemas/challenge.schema.json) |
| POST /v1/exchange | Signed challenge | [Proof](../schemas/proof.schema.json) to [grant](../schemas/grant.schema.json) |
| POST /v1/project | Assistant or returns workload | [Request](../schemas/projection.schema.json) to one of the [approved outputs](../schemas/consumer.json) |
| POST /v1/metrics | Auditor or admin | [Store](../schemas/scope.schema.json) to event counts and retired identity count |
| POST /v1/audit | Auditor or admin | Same store request to last 100 events, newest first |
| POST /v1/retire | Admin, same store | [Member](../schemas/retire.schema.json) to persistent retirement of a non-admin |

1. Build the exact next request. Compact sorted Python JSON with ASCII escaping and no NaN is the v1 encoding. Hash its bytes with SHA-256. Include this digest, actor, store and action in the intent. The action for a projection is its purpose.
2. Compare the returned intent and deployment fingerprint to the signed local roster. The fingerprint covers the canonical roster including site, revision and members. Ed25519 signs `parcelcut/v1/Challenge`, a zero byte and the encoded challenge. The offline approver uses the same construction with `Roster`. Signatures and public keys are lowercase hex.
3. Exchange the proof within 30 seconds. Send the returned 45-second grant as `Authorization: Bearer <grant>` with the exact bound body. Each challenge and grant is valid for a single successful transaction. A failed signature consumes its matching pending challenge. Reissue after a timeout. An identity retirement serializes with the identity's protected actions. Already committed work stands.
4. Treat any non-success, revision mismatch or invalid output as a handoff. Never substitute the original payload. 403 means refused authorization, 409 requires human review, 413/415/422 indicate input problems and 503 indicates an unavailable or incompatible ledger. No diagnostic includes submitted field values. The returned revision header lets an adapter recognize the approved contract.

For multiple languages, match the canonical encoding exactly, including Python's floating-point serialization. The example uses integers and strings. The reference SDK and the validated OpenAPI contract avoid hand-written signatures.

## Compile a review

The checked-in [source](../contracts/order.json) is an explicit adapter contract. The compiler follows only local component references in `GET /wc/v3/orders/{id}`, operation `getOrder`, JSON response 200. It supports the documented 3.1 profile with explicit objects, arrays and string, integer or boolean leaves. It carries the selected requiredness, array bounds and scalar constraints into closed output objects. A wildcard traverses one declared array dimension. No object-wide selections, identity fields, optional selected paths, network references, recursive models or expression evaluation.

An omitted property is not selected. Newly arrived fields outside the source inventory are also counted under R5. The verifier validates the identity and selected subtrees. It does not validate every unused billing attribute. Required dates use a real calendar check. Tightening or loosening a selected constraint, expanding the output, losing a consumer field or changing owner semantics requires a review. Changes outside the selected view are reported separately. A successful comparison never signs or promotes a release.

```sh
python -m scripts.pilot --out reports/example
python -m scripts.check --current contracts --candidate contracts --out reports/safe
python -m scripts.check --current contracts --candidate reports/example/candidate --out reports/held
```

The last command should exit 1 and identify `/total` in `changes.json` and `changes.sarif`. The original sample still passes when a field is added to the proposed view. This is why the release check compares the complete field contract as well as the example. Invalid inputs and all nonzero exit codes must block promotion. Keep the approved baseline in an independently protected branch or artifact store. Run the check using a trusted copy of the utility.

## Revision lifecycle

```mermaid
stateDiagram-v2
    [*] --> Draft
    Draft --> Review: compare to approved base
    Review --> Hold: incomplete or incompatible
    Hold --> Draft: revise or explicitly rebaseline
    Review --> Signed: owner reviews and signs
    Signed --> Staging: provision separate deployment
    Staging --> Live: fixtures and smoke pass
    Live --> Retired: retire workload
    Live --> Staging: new version
    Staging --> Rollback: verification fails
    Rollback --> Live: restore previously approved revision
```

The operational commands and rollback procedure are in the [runbook](runbook.md).
