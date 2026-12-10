# The project overview

Why `GET /projects/{owner}/{slug}/overview` (`docs/api.md` §6.11,
`maity_hub/routes/overview.py`) is built the way it is.

## Counts and facts only, each read through the path its list uses

**Id:** 7cac9af5-d2ae-43e9-9910-15c2a79c8d44
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the contract PR #189 (2026-10-22), `docs/api.md` §6.11 ("Why one endpoint, and only for these parts", approved by the maintainer); the implementation of the card (#590) and its review (seq 11091, the deleted reporter); `merges` from the owner's decision of 2026-12-09 (`context/projects.md`, f55d74ac-1758-4318-8d81-e28dee965939) and the review of its pull request (PR 2580, the merge-only read; the index plan and its timings are a review measurement on SQLite 3.46.1, before and after `ANALYZE`)
**Revisit when:** the overview needs a part that has a cheap source elsewhere, the request list's visibility rule moves out of `listed_to_all`, `relayed` and their SQL twins in `request_sql` (`plain`, `listed_to_all`, `addressed`), a project holds so many reported cards that `latest_reports`, where the database sorts and limits the ids and only those cards are read, gets slow, a ticker item other than a merge gets the subject `pull_request`, or the overview's merges read shows up in latency with a long ticker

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
judge what comes back. A long history of other ticker items changes
neither the statements nor the rows read, but not the time: the planner
reads the merges through `ix_event_project_kind_seq (project_id, kind,
seq)` and walks the project's ticker entries there, so the time grows
mildly with that history (a review measured about 3 ms at 10,000 and
15 ms at 50,000 non-merge items on SQLite; a measurement, not a bound).
`ix_event_subject (project_id, subject_type, subject_id, seq)` is not
chosen, because `subject_id` precedes `seq` and `ORDER BY seq DESC
LIMIT` would need a sort. It repeats no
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
- An index for the merge-only read, `(project_id, kind, subject_type,
  seq)` or a partial one on merge items: it would make the time flat
  (about 0.1 ms with the `ix_event_subject` plan forced, as measured by
  the review on SQLite), but `event` is the largest table, so it is a
  schema migration with MariaDB jobs, an upgrade-page entry and an index
  build on every upgrade, for a gain of milliseconds. It is the step to
  take if that time ever matters.
