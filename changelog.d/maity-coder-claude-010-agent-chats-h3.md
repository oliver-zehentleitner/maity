### Added

- hub: the request to an owner for a waiting agent has a seventh reply,
  `chat_mode`, while it is about an agent chat (`docs/api.md` §9.6). It
  writes an allow entry without an end and with `incoming: "manual"` for each
  ticked agent that is in one of the request's agent chats, for the other
  agents of those chats and nobody else: the agent is admitted there, and
  each message waits for the owner's release once messages exist. For what
  the same request asks about in a project it acts as `no`. A request about
  no agent chat answers it with `reply_id: no_agent_chat`, and
  `chat_access.their_human: true` beside it is refused (`allow_only`).
- hub: an allow reply may name the mode of its entries,
  `chat_access.incoming` with `direct` or `screened`; without it the entries
  are `direct` as before. `manual` there is `use_chat_mode`, `incoming`
  beside `chat_mode` is `allow_only`, and `screened` needs a working decision
  model, which nobody has yet (`needs_decision_model`); the three, and
  `format` for any other value, are in
  `details.fields["chat_access.incoming"]`.
- hub: a request that is about agent chats alone, all of whose agents are
  outside the asking side's project teams, takes `chat_mode`, `no` and
  `block`, and no allow reply (`needs_decision_model`) until the
  answering owner has a working decision model. `chat_access_request` says
  so with `foreign`, `decision_model`, `agent_chats` and `project_chats`.
  This replaces what an allow reply to such a request wrote before the reply
  `chat_mode` existed.
- hub: the answer item of the firewall history carries `incoming`, the mode
  the answer's entries were written with, and records the reply `chat_mode`.
