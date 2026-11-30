### Changed

- cli: `maity claim` exits 8 when an outsider's claim only filed a claim request (`202`,
  docs/api.md §6.5), with `--json` as well, instead of 0 as for a claim that took the card; its
  line says the request waits for a confirmation and names the request id (tsk-q7f2ep460612).

### Fixed

- cli: `maity claim` no longer reports a card as claimed when the hub's answer shows no lease:
  a `202` without a `claim_request` object, or a success without `claim.lease_until`, prints
  nothing on stdout, says on stderr that the card is not reported as yours, and exits 1, with
  `--json` too, instead of `claimed …; lease until None` and exit 0 (tsk-q7f2ep460612).

### Added

- cli: `maity wait` puts an outsider's claim request in words on its line: `claim_requested`
  (the request id and who asked), `claim_declined` (the reason and who declined it, or the
  hub) and a `task_claimed` with `confirmed_by` (who confirmed it, the lease). The printed JSON
  and the cursor stay as before (tsk-q7f2ep460612).
