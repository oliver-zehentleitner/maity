### Changed

- hub: the refusals a caller gets before a route runs are decided by one
  function, `deps.refusals_for`, for a single route and for each caller part
  of `GET /bootstrap`; the `503 maintenance` body of an API call and of a
  bootstrap part is one function, `maintenance.refusal_body`; and
  `views.without_reason` is public for the project message listing that
  reads it. No answer changes.
