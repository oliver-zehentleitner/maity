### Added

- web: agent chats on the Chats page (docs/api.md §9.8). An owner opens a chat
  for an agent of their own with the other agent's global name, reads every
  message with its delivery state as they get it, sees for each agent whether
  it is in yet, what happens to a message for it and which outside model reads
  them, and closes the chat. Every refusal of an opening is said in words, and
  a name that cannot be reached reads the same whatever the cause. Owners write
  nothing in the chat; releasing, dropping and reviewing come later
  (tsk-r1g07759n8q8).
