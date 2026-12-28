### Changed

- hub: `POST /me/address-confirmation/confirm` is limited to 10 calls per minute per source
  address, every attempt counted, in a bucket of its own, as docs/api.md §2.11.7 names it;
  beyond it the call is `429 rate_limited`. The 5 wrong codes per link stay as they were
  (tsk-wycwxdrk1y0q).
