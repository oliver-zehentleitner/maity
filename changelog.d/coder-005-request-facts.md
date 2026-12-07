### Changed

- hub: the large-body pre-check and every route's authentication build the request's facts in
  one place (`RequestFacts.from_scope`), the query as sent and the path as sent in both.

### Security

- hub: a server that passes no raw request path (an empty or missing ASGI `raw_path`) has every
  request that passes the query's credential check refused with `500 internal` naming the cause,
  instead of signing, gating and serving the decoded path; uvicorn always passes it, so nothing
  changes there.
