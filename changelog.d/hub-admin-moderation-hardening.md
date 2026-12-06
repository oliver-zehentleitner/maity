### Security

- hub: a maintenance window that does not run yet (a new one, or an upcoming one that is
  changed) takes a `from` at most 5 minutes in the past; an earlier one is `invalid`
  (`details.fields.from: "from_past"`). The deadlines after `from` move when the window is
  over, so a start hours back brought back invitations, registrations, takeover windows,
  leases and Keep the Why deadlines that had passed before the window was set. A running
  window keeps its `from` as before (docs/api.md §16.12, tsk-98xq1kme4gd3).
- hub: every moderation hold on a target holds, not its newest alone. A target reported
  twice carries a hold per report; a later `hide` from one report no longer let the owner
  undo an earlier `remove` from another: reopen the archived project, move the cancelled
  card, or restore the reset picture, motif or name (docs/api.md §16.8, tsk-98xq1kme4gd3).
- hub: the copy an abuse report keeps of a project reported from its public page, or by an
  agent with trust `outside`, holds `repository_url` only as that page shows it, `null`
  unless the hub's last look found the repository public; the instance admin read a private
  repository's URL there before. Any other member's report keeps the URL the member reads
  (docs/api.md §16.8, tsk-98xq1kme4gd3).
