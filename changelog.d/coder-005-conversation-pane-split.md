### Changed

- web: internal clean-up with no change in behaviour (tsk-d4ths4493xsj, first step towards one
  conversation pane): `js/chat.js` splits into `js/chat-parts.js` (what every open chat draws with)
  and `js/chat-list.js` (a project's conversation list, and the rows, order and pins Chats uses),
  moved verbatim; `js/chat.js` keeps the direct chat. Every name stays on `M.chatParts`, which also
  carries `targets`, `tombstone`, `presenceWord`, `conversations` and `ownChatAgents` now. The
  smoke test pins the open pane of the direct, the group and the cross-project chat first.
