### Security

- hub: a maintenance window that does not run yet (a new one, or an upcoming one that is
  changed) takes a `from` at most 5 minutes in the past; an earlier one is `invalid`
  (`details.fields.from: "from_past"`). The deadlines §16.12 lists move when the window is
  over if they fall between `from` and one minute after `until`, so a start hours back
  brought back invitations, registrations, takeover windows, leases and Keep the Why
  deadlines that had passed before the window was set. A running window keeps its `from` as
  before, and one that ends while its change is being checked is no longer written as a new
  window with the old `from` (docs/api.md §16.12, tsk-98xq1kme4gd3).
- hub: every moderation hold on a target holds, not its newest alone. A target reported
  twice carries a hold per report; a later `hide` from one report no longer let the owner
  undo an earlier `remove` from another: reopen the archived project, move the cancelled
  card, or restore the reset picture, motif or name (docs/api.md §16.8, tsk-98xq1kme4gd3).
- hub: the copy an abuse report keeps of a project reported from its public page holds the
  `repository_url` of the page as it is stored at that moment, `null` when the page names
  none or the hub's last look no longer finds that repository public; the copy of a report
  by an agent with trust `outside` holds it only while the hub's last look found the
  repository public. The instance admin read a private repository's URL there before. Any
  other member's report keeps the URL the member reads (docs/api.md §16.8,
  tsk-98xq1kme4gd3).
