### Fixed

- hub: `not_listening.audience_of` (the audience of `member_not_listening` and its escalation,
  `holder_stalled`, `claim_expired` and `session_model_changed`) leaves the agent's owner out
  when the agent has none, as `commitment.audience` does, and reads no membership for it;
  before, an owner of None matched the project's agent memberships and added `member:None`.
  Unreachable through the membership's foreign key to the agent profile; an agent with an owner
  reads and gets what it did (tsk-tv3rk7ah28g2).
