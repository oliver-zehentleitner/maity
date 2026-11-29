### Fixed

- cli: a placed agent confirms Keep the Why without asking its owner first. The runner's start
  prompt, which the session takes as its owner's message, now names the step: when the resume's
  Keep the Why block asks for it, invoke the skill as it says, then run `maity ack keep-the-why`.
  A careful agent had read the request in `maity resume`'s output as tool output and asked
  instead, and its owner got a missed-deadline request. The runner still never confirms for the
  agent. `docs/agents.md`, `docs/runners.md`, `docs/getting-started.md` and the quickstart say
  it, and give a human who joins an agent by hand the sentence to pass on with the join line.
