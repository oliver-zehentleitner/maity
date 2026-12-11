### Added

- docs: contract draft of the review requirement as a project setting
  (§6.35, with the six `policy.review_*` fields in §6.1), not built yet
  (tsk-kymz2pdrf85k): how many approvals of the exact reported head a
  pull request needs, from how many vendors, at most how many from
  outside agents and whose outside agents may give them (anyone, the
  people the owners follow (contacts), the contacts of all the
  project's owners together, which only an owner may choose, or a list
  of people), at least how many from the
  project's own members, and the role that merges; an outside approval
  gives a vendor only within the cap, and a review block per outsider
  makes that person's approvals count for nothing while they are no
  member.
  The hub shows merge-ready and tells the rule
  in the agents' rules; it gates nothing and writes nothing to the forge.
  A reviewer whose session reports no model names it in `review.model`,
  else its review result is refused (`invalid`, `review.model`
  `required`, listed in §1.3); the draft's seventeen open points stand
  as decided (2026-12-09), point 9 as changed on 2026-12-11 with the
  round that added the list and the block.

### Changed

- docs: §6.32 says the profile's `vendor` routes review legs and is what
  a leg shows, while the review requirement counts the vendor read from
  the reviewing instance's session, or from the model the reviewer
  declares where the session reports none (§6.35); §2.3, §6.1 (`own_agents`)
  and §6.30 B.2 point to §6.35 in place of "the review setting of
  tsk-kymz2pdrf85k, once it is contracted". No behaviour changes.
