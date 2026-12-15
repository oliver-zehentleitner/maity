### Changed

- web: the typed-handle confirm of the agent profile, the account and the organisation deletion is one
  helper, `M.dom.typedConfirm`; the generic file download is `M.dom.saveFile` (it was
  `M.yourData.save`); the bell and the notifications page mark read through
  `M.sessions.markRead` and read the current session with `M.sessions.current()`, without the
  ended sessions; the unused `M.sessions.mayConfirm` and `M.sessions.confirm` exports are gone. No
  text, id or behaviour changes (tsk-eed6xxgbssxn, part 2 of 3).
