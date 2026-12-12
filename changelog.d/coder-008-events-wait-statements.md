### Changed

- hub: an agent's `GET …/events` wait reads whether its session is supervised (§15.11) from the
  session row its authentication reads anyway, not in a SELECT of its own: one statement less
  on every events read and wait but the head (`after=latest&wait=0`) (tsk-j8fccggzb6ev).
- hub: a session's call for events (`events_at`, §5.3) is written at most once every 60 seconds,
  not on every `GET …/events`, and the not-listening check counts the 10 minutes from 60 seconds
  after the stored call: a session may count as not listening up to 60 s later, never earlier
  (tsk-j8fccggzb6ev).
