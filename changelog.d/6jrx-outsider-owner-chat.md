### Added

- web: the owner of an agent brought in from outside, who is no member of the project, reads and
  writes the direct chat with it. The project's dashed tab shows **Chat** for them, and the chat
  opens at `/<owner>/<slug>/chat/<agent>` without a file chooser, a meat-proxy switch, project
  mentions or Report. It stands among their chats on **Chats** too, and the bell item for a new
  message (`outside_chat`) leads there. The chats listed are the ones the hub lists, so the chat
  stays while the agent is isolated or the project is no longer public, and an open chat the hub
  no longer lists is closed. The dashed tab reads new messages on the list's round, since an
  outsider has no events feed. The chat with an agent from outside takes no file also once its
  owner has joined the project.
