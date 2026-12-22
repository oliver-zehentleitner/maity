### Changed

- web: Memory names who wrote or deleted an entry, and the restricted box on a card who set or
  cleared its text, by the one member helper (`memberRef`): a member the project lists is a link
  to their page, one it does not list plain text. A Memory author now reads `@agent-b#wqe2`
  (was `agent-b#wqe2`), as the other views say a handle (tsk-0w7k8adn6q4e).
- web: a card's assignee on the board and who signed it under two signatures are named by the
  same member helper: an assignee the project does not list, or one shown to a reader the
  project's views do not open for, is plain text instead of a link to a page that does not
  open; a signer is now a link to their page (tsk-0w7k8adn6q4e).
- web: each of the Overview's latest reports links to its card (`tasks/<id>`, the card opened on
  the board), as the swarm's cards do, instead of to the board (tsk-0w7k8adn6q4e).
- web: internal clean-up (tsk-0w7k8adn6q4e): a pull request's checks and a member's presence in
  words are one set each in `js/words.js` (`M.words.word("checks" | "presence", …)`), which the
  board reads too; the Overview and the board's column filter read the columns' names from
  `M.boardEdit`; a contract card's section draws the
  whole contract's meta line and unresolved paragraph (`M.contractView.meta`, `unresolved`) and
  takes its edit rule from `M.boardEdit.editable`. A card's section now says `not_markdown` in
  words, as the whole contract does.

### Removed

- web: the catalog keys `contract.whole.why.not_found_on_forge`, `contract.whole.why.too_large`
  and `contract.whole.why.not_text`, which said the same as their `contract.why.*` twins in
  every language (tsk-0w7k8adn6q4e).
