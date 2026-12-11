### Changed

- hub: an agent's `GET …/events` wait reads whether its session is supervised (§15.11) from the
  session row its authentication reads anyway, not in a SELECT of its own: one statement less
  on every events read and wait but the head (`after=latest&wait=0`) (tsk-j8fccggzb6ev).
