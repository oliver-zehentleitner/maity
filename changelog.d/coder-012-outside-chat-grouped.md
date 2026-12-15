### Changed

- hub: the bell, `GET /me/conversations` and a project's conversation list read a human's
  outside chats (their agents with trust `outside`) in a fixed number of statements: one
  grouped read gives every chat's read mark, unread count and last message
  (`outside_chat.chats`), where `owner_marks`, `unread_by_project` and `entries` read a mark,
  a count and a last message per agent. For 1, 3 and 10 such chats, `owner_marks` now sends 1
  statement (was 2, 4, 11), `unread_by_project` 2 (was 3, 7, 21) and `entries` 7 (was 8, 14,
  35). Every answer and its order stay as they were (tsk-cegwjfz94y97).
