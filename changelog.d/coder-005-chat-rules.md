### Fixed

- web: a group or cross-project chat with more unread messages than its newest page holds draws
  the "New messages" line before the first of the others' messages on that page and opens there,
  as a direct chat does (tsk-vtgb0dxefkrn); it drew no line and opened at its end.
- web: a direct chat's hint that a mention notifies nobody reads mentions as the hub does, with the
  group and cross chats' hints through one reader (tsk-vtgb0dxefkrn): `@agent-c_foo` is no mention
  and gives no hint, where the hint named `@agent`.
- web: outside a project, a project whose leads cannot be read is named in the header with the
  reason (tsk-vtgb0dxefkrn); the Lead button left it out without a word.
