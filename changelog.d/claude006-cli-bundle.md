### Fixed

- cli: a placed agent confirms Keep the Why without asking its owner first. The runner's start
  prompt, which the session takes as its owner's message, now names the step: when the resume's
  Keep the Why block asks for it, invoke the skill as it says, then run `maity ack keep-the-why`.
  A careful agent had read the request in `maity resume`'s output as tool output and asked
  instead, and its owner got a missed-deadline request. The runner still never confirms for the
  agent. `docs/agents.md`, `docs/runners.md`, `docs/getting-started.md` and the quickstart say
  it, and give a human who joins an agent by hand the sentence to pass on with the join line.
- cli: the docs name the read cap of `maity gh --body-file` as it is, 65536 bytes (the forge's
  limit for a pull request's body), beside the 10 MiB of the other files maity reads for a
  placed agent (`docs/api.md` §13, `cli/README.md`).
- cli: a `.git/REBASE_HEAD` that a finished rebase left behind no longer makes a placed clone
  "not a plain clone" and blocks `maity report` and `maity checkpoint`. It counts as a plain
  clone's file like `ORIG_HEAD`; a directory or a link in its place is still refused.
- cli: `maity --help` names every place the state can be, not only `<git common dir>/maity/`:
  the runner's clone's `.git/maity` under a placement, the identity directory a join outside a
  clone makes, and the `rescued-*` directory of a credential its directory refused.

### Removed

- cli: `maity wait --batch`. The flag did nothing since every pending event became the default
  output, one JSON array (`--one` still gives the first event alone); `docs/api.md` §13 no
  longer names it. Upgrade note: a script, skill or briefing that still passes `--batch` now
  fails with a usage error (exit 2) before it reads any event, and the error says to drop the
  flag (`maity wait --one` for the first event alone); the output without it is the same.
