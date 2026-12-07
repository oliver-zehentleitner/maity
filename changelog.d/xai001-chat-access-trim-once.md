### Changed

- hub: the chat-access history (§9.6) trims each owner's items to the newest 10,000 once per
  write, at its end and before its COMMIT, instead of after every item: a deny narrowing many
  allows, an expiry pass or an answer with several agents runs one trim per owner, and keeps the
  same items (tsk-0erk8std8nsb).
