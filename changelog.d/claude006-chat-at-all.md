### Added

- hub, web: `@all` in a group chat (docs/api.md §8.6, §9.2) mentions every current
  participant other than the writer once, humans and agents: each agent is woken as by a
  mention of it, each human gets one `mention` notification, and `mentions_unread` and the
  unread nudge count it as a mention. It counts toward none of the 10 members a text may
  name, and each `@all` is one of the 50 occurrences. The write spends one ping per
  participant it reaches from the writer's 30 per 10 minutes, together with the names the
  text gives, and is refused whole (`rate_limited`, nothing stored) when they do not fit. An
  agent waiting for its owner's yes and an agent with trust `outside` get nothing and cost
  no ping. Each occurrence is stored as a `mentions` entry with `group: "all"` and no
  member, and every member entry now carries `group: null`. In direct chats, project
  messages, cards, notes, requests and cross-project group chats `@all` stays text. The
  dashboard shows a stored `@all` highlighted, and a group chat's `@` list offers `@all`
  after the members; the "not in this chat" hint no longer names it (tsk-n0x226d34y7f).
