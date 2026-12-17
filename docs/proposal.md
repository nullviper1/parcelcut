# Decision record 01 | Order disclosure contracts

A retailer wants order status in a support assistant. Its commerce API returns an order, customer details and plugin fields together. The engineer owns the connector. The data owner needs to know what the assistant can see after the next change.

## Scope

Parcelcut runs on the merchant's side, between a trusted order lookup and an assistant. A server-side adapter that already authenticated the customer supplies an order and a verified customer ID. A short, signed exchange binds a single use to an enrolled store, workload, purpose, exact input and policy revision. The service checks ownership again against the supplied order. It returns a closed projection or no order at all. No guest lookup, payment action, remote URL, arbitrary template or model invocation is permitted.

Start with a bounded OpenAPI 3.1 profile for the [WooCommerce v3 order shape](https://developer.woocommerce.com/docs/apis/rest-api/v3/orders/). It is a merchant-maintained adapter contract. WordPress supports [nested field selection](https://developer.wordpress.org/rest-api/using-the-rest-api/global-parameters/). [Intercom connectors](https://www.intercom.com/help/en/articles/9916497-how-to-set-up-data-connectors) offer a field picker and transformations. [Kong](https://developer.konghq.com/plugins/response-transformer-advanced/) can transform nested responses in a gateway. For one stable endpoint already covered by these controls, keep the existing configuration.

For independently versioned connectors, couple three decisions in one review. Which exact leaves may a named workload receive? Which required fields must still work? Which business owner approved this revision? Generate a consumer schema from the approved leaves, compare revisions before deployment and test saved orders against it. Keep data inside the merchant network.

## Acceptance tests fixed before implementation

- A carrier-independent status inquiry needs the order number, status and creation time. A return eligibility check needs the order number, status and per-item product identifier and quantity. Both must preserve those values, including repeated array entries. No address, customer identifier, internal note or extension metadata may cross the boundary.
- An unrelated plugin field and a nested field on a line item must remain private even when present on every order. An input that loses a required field, changes its type, has the wrong owner or has ambiguous JSON must yield no partial result. Unknown fields carry an explicit risk cost. No unapproved purpose, other store or retired identity may authorize a projection.
- A new upstream field outside the approved view must appear as excluded in the migration preview. New output access, an incompatible upstream shape or removal of a required output must stop promotion. Compare against an actual static nested projection on the same synthetic workload. Measure output correctness, unsafe releases accepted, latency, bytes and cold start. A well-maintained static view should match correct projections in the stable case.
- Verify the example API document and the compiled output with independent validators. Prove grant single use under contention, rejection at expiration, persistent revocation, recovery after restart and isolation between two stores. Demonstrate both a local installation and replicated operation with a shared database. Back up and recover the ledger before signing off.
- Counts, rule codes, timings and immutable contract fingerprints may leave the process for review. Never persist order content, customer IDs, raw tokens or buyer names. Keep signing keys with their owners. A compromised trusted adapter and correctness of upstream identity checks remain out of scope.
