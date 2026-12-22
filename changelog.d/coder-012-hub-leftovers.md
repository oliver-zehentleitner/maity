### Changed

- hub: a claim request's item `{id, member_id, instance, requested_at}` is built by one
  function, `claim_requests.item`, for the request's own view and the card's
  `claim_requests`. The bytes are unchanged (tsk-9xa700wfatfh).
- hub: `namespace.kept_holders` reads the length and product-word rule from
  `paths.kept_from_new_claims`. It still leaves out reserved first segments and `lt-<digits>`,
  and names the same holders (tsk-9xa700wfatfh).

### Removed

- hub: `ticker.write`'s `held` parameter, which no caller passed. The payload still carries
  `held: []` (tsk-9xa700wfatfh).
- hub: `merged.outsiders_work`, which only forwarded to `own_approvals.outsiders_work`, and
  the unused connection argument of `claim_requests.tokens` (tsk-9xa700wfatfh).
