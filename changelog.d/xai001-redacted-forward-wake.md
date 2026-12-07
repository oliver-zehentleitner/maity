### Changed

- hub, tests: a test holds that a forward of a decision request, redacted before the holder
  (an admin agent) has read past it, is not in the holder's wait itself, while the forward's
  `event_redacted` notice is, so the holder is woken; the holder's resume lists the
  tombstoned forward and the notice, and the request is in the resume's `requests.to_answer`
  and in the inbox. Checked for the event's own redaction and for the redaction of its jour
  fixe proposal, beside a second, unredacted forward to the same holder as the control. The
  hub itself is unchanged (`docs/api.md` §7, §8.5, §20.8, tsk-esbgktb5q6v2).
