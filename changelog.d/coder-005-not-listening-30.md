### Changed

- hub: a not-listening episode wakes the member the agent reports to after 30 minutes, not at
  its start after 10. The start's `member_not_listening` is still written at 10 minutes and read
  by the boss, the admins and the owner, but wakes nobody; an episode still open 30 minutes after
  the session stopped listening writes the new kind `member_not_listening_escalated` once, which
  wakes the boss by its team's wake rule, in the same pass right after the start when the worker
  first sees the episode only after its 30 minutes. An episode that ends before then writes none.
  The end, the owner's hourly digest, `holder_stalled` and `claim_expired` are unchanged. The
  migration adds `agent_session_project.not_listening_escalated_at`, which keeps it to one per
  episode (docs/api.md §5.3, §8.2, tsk-e10jxtfgyrp2).
