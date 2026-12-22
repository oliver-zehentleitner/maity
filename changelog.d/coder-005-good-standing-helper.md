### Changed

- hub: whether the caller's own session is in good standing is read in one place
  (`sessions.caller_in_good_standing`), and the 403 `forbidden` with `details.reason:
  not_in_good_standing` is built in one place (`sessions.not_in_good_standing`); accepting an
  invitation, a card's restricted text, the address change and its approval, turning a mail path
  back on and the second factor's proof without a password use them. Every answer keeps its
  status, code, reason and message (docs/api.md §2.6.5, tsk-deq6rbw1evy6).
