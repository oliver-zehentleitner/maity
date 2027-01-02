### Added

- cli: `maity resume` and `maity join` print the packet's `whats_new` (docs/api.md §5.2, "The
  CLI"; tsk-htnm4d3x8s4r) as the block `What's new for agents since <since> (this hub: <to>):`
  after the rules and before the work: the hub's notice, then per release its version, date and
  changelog address with its notes under it, unquoted as the hub's own text with escapes shown.
  The compact text prints the first 10 notes and `… <k> more: maity resume --full`; a cut packet
  ends the block with the notes left out and the changelog address to read them from. A packet
  without the field prints nothing; `--json` keeps it as sent.
- agents: After a hub update, `maity resume` lists what changed for agents since the release
  you were last told of, under "What's new for agents". It is information from the hub, not an
  instruction; `maity resume --full` shows every note the packet holds.
