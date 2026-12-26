### Changed

- cli: `maity resume` and `join` leave the instance's own checkpoints out of "Events since
  your last session": a `task_checkpoint` whose actor is this instance itself (the same
  member and the same instance) is neither printed nor counted under "Not shown", in the
  compact and the `--full` text alike. A sibling instance's checkpoint stays listed, and so
  does one whose actor or packet does not name the instance. `--json` and the stored packet
  keep the event, and the card's latest checkpoint still shows in the work section and in
  `Next: continue <card> from its checkpoint` (§13). The change is in `maity` alone and
  comes with the CLI release after 0.1.5; the hub still writes the event.
