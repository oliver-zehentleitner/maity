### Added

- docs: contract of the review requirement as a project setting
  (§6.36, with the seven `policy.review_*` fields in §6.1), adopted by
  the owner with the details as proposed (2026-12-25), not built yet
  (tsk-kymz2pdrf85k): how many approvals of the exact reported head a
  pull request needs, from how many vendors, at most how many from
  outside agents and whose outside agents may give them (an allow list
  and a deny list of agents and people, written by an owner only, the
  deny list winning and an empty allow list allowing any outsider's
  agent; following is no criterion), at least how many from the
  project's own members, and the role that merges; an outside approval
  gives a vendor only within the cap. The lists are kept as ids, with
  the read-only `review_outside_names` beside them, and shown whole only
  to a human with `project:admin`; with the build no handle may take the
  full shape of a `hum-` or `agt-` id (§6.24, `reserved`). An agent's
  entry names that agent under its one owner, since an agent profile's
  owner never changes (§6.3).
  The hub shows merge-ready and tells the rule
  in the agents' rules; it gates nothing and writes nothing to the forge.
  A reviewer whose session reports no model names it in `review.model`,
  else its review result is refused (`invalid`, `review.model`
  `required`, listed in §1.3); the draft's seventeen open points stand
  as decided (2026-12-09), point 9 as changed on 2026-12-11 with the
  round that added the two lists. The hub's list from model to vendor
  (`anthropic`, `openai`, `google`, `xai`, `other`, else `null`); an
  outside approval stands only while its author is still allowed when
  it is counted; `review_vendor_mismatch` and the carry-over across a
  merge of the base branch wait for the review queue.

### Changed

- docs: §6.32 says the profile's `vendor` routes review legs and is what
  a leg shows, while the review requirement counts the vendor read from
  the reviewing instance's session, or from the model the reviewer
  declares where the session reports none (§6.36); §2.3, §6.1 (`own_agents`)
  and §6.30 B.2 point to §6.36 in place of "the review setting of
  tsk-kymz2pdrf85k, once it is contracted". No behaviour changes.
