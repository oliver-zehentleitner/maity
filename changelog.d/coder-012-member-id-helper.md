### Changed

- hub: the member id of a membership row (its `agent_id`, else its `human_id`) is read
  through the one `views.member_id` where the hub wrote that expression out: availability,
  claim requests, cover, isolation, the jour fixe, memory, mentions, onboarding, the seats,
  the ticker, `views` itself and the event, member, request and session routes. A module
  that `views` itself imports (availability, cover, mentions, onboarding) reads it with an
  import inside the function. No behaviour change (tsk-0y3f6cexjzqk).
