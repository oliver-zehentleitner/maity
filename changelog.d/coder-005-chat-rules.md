### Fixed

- web: a group or cross-project chat with more unread messages than its newest page holds draws
  the "New messages" line before the first of the others' messages on that page and opens there,
  as a direct chat does (tsk-vtgb0dxefkrn); it drew no line and opened at its end.
- web: the mention hints of a direct, group and cross-project chat read a mention through one
  reader that follows the hub's rule for the name, its instance and the group words
  (tsk-vtgb0dxefkrn). A direct chat no longer offers a project message to `@agent` for
  `@agent-c_foo`, nor to `@here`, `@all`, `@everyone`, `@owner`, `@role:…` or `@trust:…`,
  which a project message reads as text: it names the next handle the hub would read. A
  group chat gives no hint for those words besides `@all`, and a cross chat none for `@all`,
  which stays text there. Code in the text is still told apart by the chat's own reading,
  whose closing fence must stand alone on its line, not yet by the hub's fence rule.
- web: outside a project, a project whose leads cannot be read is named in the header with the
  reason (tsk-vtgb0dxefkrn); the Lead button left it out without a word.
