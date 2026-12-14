### Changed

- web: on Chats, a failed re-read of the open chat (the walk back over what is shown, a group
  chat's own re-read, a direct chat's delivery check) stays in the pane's status line until the
  next refresh succeeds, instead of being cleared at once by the same refresh's read of new
  messages; whatever else fails in a refresh is said there too, instead of being dropped
  (tsk-rv7vhc2fj3e5).
