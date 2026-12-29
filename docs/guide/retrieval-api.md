# Retrieval API

The reviewed HTTP contract is [`api/openapi.yaml`](../../api/openapi.yaml). It is stored as JSON-compatible YAML to avoid emitter-specific changes. The running service exposes `/openapi.json`, `/docs`, and `/redoc`. A software release publishes the contract; consumers pin a release, not a moving branch. Request/response shapes, validation and non-disclosure are tested against the extracted source implementation.

The API uses `/v1`. It exposes document issuer/designation lookup, work-oriented document search, document details/edges/validity/rights/segments/work structure and free graph export. `/v1/export` is not the database-release download endpoint. Consult the schema for required jurisdiction parameters, field types and response codes.

`GET /v1/documents/search` combines exact/text matching and semantic candidates, groups editions by work, ranks the text tier ahead of semantic candidates, and supports issuer filtering and pagination (`limit` 1–100, default 20; nonnegative `offset`). It does not expose independent keyword/semantic mode selectors or global chunk similarity. Ranking may change between knowledge releases without changing the contract, but rights filtering and response shapes must not.

Missing and jurisdiction-invisible documents are indistinguishable (404). A visible document can still have no citable segments; inspect its rights response. Free export uses the existing rights gate, not caller assertions. Validation failures use the existing 400 convention, unavailable storage returns 503, and rate limiting returns 429.

## Input limits

`jurisdiction` must be two upper-case letters. A well-formed code the instance does not serve is not an error; it finds nothing. Search terms, issuers and designations may have at most 200 characters and no control characters. Other values answer 400 before they reach the database.

## Rate limits

Every request to `/v1` counts per fixed one-minute window, including requests ending in 404:

| Variable | Counts per | Default |
|---|---|---|
| `NORMLY_API_REQUESTS_PER_MINUTE` | browser id (`X-Normly-Anon-Id`) and client address | 300 |
| `NORMLY_API_REQUESTS_PER_ADDRESS_PER_MINUTE` | client address alone, IPv6 per /64 prefix | 900 |

The defaults are starting points, not measured values. An invalid value fails the start of the service. A refused request answers 429 with `Retry-After` set to the end of the window. The browser id is chosen by the client, so only the address limit bounds a caller that keeps changing it; an id that is no UUID is ignored. A request refused by the caller's own limit does not count against the address, so others behind the same address keep their share. Spent buckets are kept for ten minutes.

Callers that act for a user, such as the `web_app` chat, must pass on that user's `X-Forwarded-For` address and `X-Normly-Anon-Id`; otherwise all their users share one budget.

## Deployment and compatibility

The service's forwarded-header trust assumes a trusted reverse proxy is its only ingress. Never expose it directly to untrusted callers while trusting their forwarded headers. Keep database access private.

Query and passage embeddings use the same pinned e5 model and separate `query:` / `passage:` prefixes. Set `NORMLY_EMBEDDING_MODEL_PATH` to prepared local weights with the preparation command's identity metadata (or the exact pinned Hugging Face cache snapshot); there is no runtime download fallback. Unknown model identities and wrong vector dimensions are refused. Retrieval needs the embedding runtime but never Docling. Compatibility of the imported release and runtime model must be verified before readiness.

Breaking HTTP changes need a new API major. Additive changes must update the reviewed contract and tests explicitly. Passage-search/batch/notification additions requested by the web application cutover are separate approval gates, not silently supplied by document search.
