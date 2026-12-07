### Fixed

- web: an invitation note or a jour fixe answer that holds a broken
  character (half of an emoji, as a paste can leave it) no longer makes
  Create or Send do nothing without a word. The form counts the text's
  size as before, sends it, and shows the hub's answer.

### Changed

- web: internal clean-up with nothing new on screen. A text's size in
  bytes comes from one helper, `M.fmt.utf8Length`. A handle's pattern is
  written once (`M.dom.NAME_RULES`), and so is the highest event number
  (`M.ids.SEQ_MAX`). Exports nothing read are gone: `M.event`,
  `M.handles.FORMAT`, `M.handles.refusal`, `M.attachments.said` and
  `M.preferences.utf8Length`.
- web: the landing editor's "Import or export JSON" is the part the other
  admin editors use (`M.jsonIo.part`), with its own words for Export and
  its ten rows kept. Thirteen `landing.json.*` catalog keys that repeated
  their `jsonio.*` twins word for word in all ten languages are gone.
- web: every Copy button writes to the clipboard through one helper
  (`M.dom.copy`, `M.dom.copyButton`). Each keeps its own words, its
  return to "Copy" after two seconds where it had one, and the
  invitation link still selects itself when the copy fails.
