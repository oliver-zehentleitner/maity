# The project overview

Why `GET /projects/{owner}/{slug}/overview` (`docs/api.md` §6.11,
`maity_hub/routes/overview.py`) is built the way it is.

## Counts and facts only, each read through the path its list uses

**Id:** 7cac9af5-d2ae-43e9-9910-15c2a79c8d44
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the contract PR #189 (2026-10-22), `docs/api.md` §6.11 ("Why one endpoint, and only for these parts", approved by the maintainer); the implementation of the card (#590) and its review (seq 11091, the deleted reporter); `merges` from the owner's decision of 2026-12-09 (`context/projects.md`, f55d74ac-1758-4318-8d81-e28dee965939) and the review of its pull request (PR 2580, the merge-only read; the index plan and its timings are a review measurement on SQLite 3.46.1, before and after `ANALYZE`), and the lead's ruling on its second review (2026-12-10): the index of its own, without `redacted`; its CI on SQLite (2026-12-10), where the own-approvals count's plan test failed, and the probe of the index shapes measured then on SQLite (VM steps, before and after `ANALYZE`)
**Revisit when:** the overview needs a part that has a cheap source elsewhere, the request list's visibility rule moves out of `listed_to_all`, `relayed` and their SQL twins in `request_sql` (`plain`, `listed_to_all`, `addressed`), a project holds so many reported cards that `latest_reports`, where the database sorts and limits the ids and only those cards are read, gets slow, a ticker item other than a merge gets the subject `pull_request`, redacted merges become common, the hub starts running `ANALYZE` on SQLite or an SQLite upgrade stops preferring the narrower of two equally rated indexes, or the write cost of the event indexes shows up

The endpoint returns the board's column counts, the open requests as
counts (never a title), the latest report per card, and the ticker's
recent merges no listed report names. The reports come from the
card's `report` field: the database sorts the ids of the reported cards
by `reported_at` (then `updated_at`, id) and cuts them to `limit`, and
only those cards are read in full. The merges are the ticker's own items
read and shaped as `GET …/ticker?type=merge` serves them to the caller
(`ticker.merges`), with a query that reads merge items only: SQL keeps
the subject `pull_request` (which only `ticker.write_merge` writes), no
redacted item and nothing in the reader's hidden windows, in batches of
`limit` plus the PRs the reports name, and the ticker's reader rules
judge what comes back. The read seeks its own index,
`ix_event_project_kind_subject_seq (project_id, kind, subject_type,
seq, subject_id)`, to the project's pull request items in seq order (migration
`20261210125948_event_merges_inde`), so a long history of other ticker
items changes neither the statements, nor the rows read, nor the work
inside the query: on SQLite the plan names that index with no sort, and
the query's VM steps stayed at 88 with 450 more non-merge items (a test
asserts both; on PostgreSQL and MariaDB it checks only that the index
exists). `redacted` is not in the index: a redacted merge is rare and is
left out among the few rows the seek returns, and without it the index
serves any later per-subject-type ticker read too. `subject_id` after
`seq` serves no seek. It keeps the index wider than `ix_event_subject
(project_id, subject_type, subject_id, seq)`: a read of one card's
events (the own-approvals count, a card's probe observations) matches
`project_id`, `kind` and `subject_type` of this index as well, three
equalities on either, and SQLite without statistics (the hub runs no
`ANALYZE`) rates those the same and takes the narrower index. With
`(project_id, kind, subject_type, seq)` that was this one, and the
own-approvals count walked every task message of the project (CI,
`test_the_count_reads_the_cards_results_through_their_two_indexes`; in a
probe with 3,000 task messages over 300 cards, 15,011 VM steps against
131 through `ix_event_subject`). With `subject_id` last, the count and
the probe read take `ix_event_subject` again (131 and 117 steps), and
the merges (181 steps) and `merged.py`'s `task_merged` read (51) keep
this index, before and after `ANALYZE`. Two tests name the index their
read takes: the own-approvals count's and the merges'. The index costs a
build over every row of `event`, the largest table, at the upgrade that
adds it, and a little write cost on every event. It repeats no
member view: a reporter is
`{member_id, handle, display_name, avatar_url}`, and a deleted account is
shown as `Deleted account` (§2.9). The request counts cover exactly
what `GET …/requests?status=open&to=all` lists: one grouped statement
restates `listed_to_all` and `inbox.addressed_to`, the rest goes through
`relayed` and `listed_to_all` themselves, so a count can never include a
request the caller could not list.

**Reason:** each of the parts has no cheap source otherwise. The
board would be paged through card by card, the requests page by page,
the reports sorted in the browser, and the merges paged out of the
ticker and matched against the reports there. A title or a full member view
would give a second place for a visibility rule to go wrong. Reports
come from the card because the earlier ones exist only as
`task_reported` events, whose audience is limited.

**Rejected alternatives:**
- The dashboard computing the counts from the existing lists: unbounded
  paging for closed cards and for requests.
- Reports from the event log: its audience is narrower than
  `project:read`, so the overview would show different reports to
  different readers.
- The merges through the ticker listing's own read, every ticker item
  in batches of 200 with its reader lookups and the type filtered in
  Python: with few merges and a long history of other items it walked
  the whole ticker on every overview (the review of PR 2580).
- The merge-only read without an index of its own, statements and rows
  bounded only: the planner read it through `ix_event_project_kind_seq
  (project_id, kind, seq)` and filtered the subject after the index, so
  it walked every newer ticker entry of the project. A review measured
  the query on SQLite at 91 VM steps with two merges and 2,341 after 450
  newer non-merge items (and about 3 ms at 10,000 and 15 ms at 50,000
  such items). `ix_event_subject (project_id, subject_type, subject_id,
  seq)` is not chosen for it: `subject_id` precedes `seq`, so `ORDER BY
  seq DESC LIMIT` would need a sort.
- `redacted` as a fifth column before `seq`: it lets the seek skip
  redacted merges too, but those are rare, and the column ties the index
  to this one read.
- Accepting the own-approvals count's new plan through
  `(project_id, kind, subject_type, seq)` and changing its test: the
  plan is not as good, it seeks a project's task messages, not a card's
  (15,011 VM steps against 131 in the probe above).
- `(project_id, subject_type, kind, seq)`: the same three equalities and
  the same width, so it took the count just the same (15,011 steps).
- `(project_id, subject_type, seq)`, no `kind`: the count goes back to
  `ix_event_subject`, but `merged.py`'s read of a project's
  `task_merged` events took it and walked every task event (30,060
  steps against 61), and after `ANALYZE` the merges went back to
  `ix_event_project_kind_seq` (15,191 steps).
- A partial index on the merges alone: MariaDB has none.
