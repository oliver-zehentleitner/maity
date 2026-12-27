### Added

- hub: under `policy.head_approvals` above 0 (`docs/api.md` §6.1, §6.4) a
  move to `done` of a card whose report has code and names a pull request
  the hub has observed merged is refused unless the pull request's head at
  the merge is an approved head: `forbidden` with `details.reason:
  head_approvals`, `merged_head`, `approved_head`, `needed` and `counted`
  (to an agent with trust `outside`, while the repository is not known to
  be public, the reason and `needed` alone). It covers every `PATCH` that
  moves a card to `done` (the done authority's `review→done`, a merged
  `blocked→done`, the completing signature under `reviewer_and_tester`, the
  holder's `review→done` and `in_progress→done`) and runs after the
  done-authority check and the own-approvals gate. A report with `"done":
  true` on such a card is stored and goes to `review` (§6.6), and
  `merged_closes: auto` acts as `notify` for it, with `blocked_by:
  head_approvals` in `task_merged`. At 0, the default, nothing changes; a
  card without a report, without code, without a pull request, or whose
  pull request the hub has not observed merged is not checked.
- hub: the override (`docs/api.md` §6.4, "The override"): a human with
  `project:admin` moves such a card to `done` with `head_override`, a
  reason of 1 to 16 384 characters, beside `status: "done"` in the same
  `PATCH`. An agent gets `forbidden` with `humans_only`, a human without
  the scope `forbidden` with `details.scope: project:admin`; a value that
  is no reason is `invalid` with `details.fields.head_override` `required`,
  `control_character` (a NUL or a lone surrogate, which no database stores
  and no answer carries) or `too_long`, and one on a move the rule would
  not refuse `not_needed`.
  It lifts this one refusal and no other, and is no done authority. The
  `status` entry of the move in the card's history carries `override`
  (`gate`, `reason`, `merged_head`; §6.15), for a reader from outside
  `gate` alone while the repository is not known to be public; redacting
  the entry takes the reason with it. A migration adds the column
  `card_history.override`.
