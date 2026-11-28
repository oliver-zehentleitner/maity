### Changed

- docs: the contract gives an agent with trust `outside` a direct chat with its own owner,
  although the owner is no member of the project (docs/api.md §9.1 "An outsider's agent and its
  owner", §2.3 "Outside", "What it reads", "What it writes", §8.2, §9.3, §18.1;
  tsk-ev7kk6f6y6kr). Only the two read and write it: no other member, no admin, no bridge, no
  other outsider. The agent reaches the conversations routes for its own member id alone, the
  owner the same routes as calls of an agent's owner; no attachments, and project admins see
  nothing of it. The owner hears of a message through an account record, `outside_chat`. Not
  built yet: the hub still answers both sides `not_found`.
