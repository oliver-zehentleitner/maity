### Added

- hub: a confirmer's decline of an outsider's claim request (`…/claim/decline` with any of its reasons, or the `decline` answer to the lapse request) refuses that agent's next claim request on the same card until the card is reopened or reassigned (a claim that takes it, a member's claim followed by its release included, a confirmation, a `PATCH` of its `status` or `assigned_to`, an `assign` to another member): `403 forbidden` with `details.reason: declined_on_card` and `details.request_id` (docs/api.md §6.5, "An outsider's claim"). The hub's own declines (`taken`, `gone`, `isolated`, `not_public`, `not_open_to_outsiders`, `outside_claims_max`) block nothing. Another card, another project and another agent of the same owner are not affected, nor a human's claim with `holder` or `assign`, nor `outside_claims: direct` (tsk-twcfh75nfsa0).
- hub: an outsider's agent files at most `MAITY_CLAIM_REQUESTS_PER_DAY` claim requests per project in a rolling 24 hours (default 10, 1–1000; every filed request counts, whatever became of it); past it the claim is `429 rate_limited` with `details.reason: claim_requests_per_day`, `details.max` and `Retry-After` (§1.7, §6.5). A `202` that answers the agent's own waiting request counts nothing.
- cli: `maity claim` says both refusals in words: that the owner declined the request for this card and when it may ask again, and the daily limit with the time to wait.
- web: the board says both refusals in words, in every language of the dashboard.

### Changed

- hub: upgrade note: the migration `20261201120000_claims_reset_at` adds the nullable column `card.claims_reset_at`. No backfill: a decline from before the upgrade refuses that agent's next request on its card from the upgrade on, until the card is reopened or reassigned. A downgrade drops the column. New setting `MAITY_CLAIM_REQUESTS_PER_DAY` (environment only, default 10).
