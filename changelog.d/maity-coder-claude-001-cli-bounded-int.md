### Changed

- cli: every whole-number option reads its value by one rule, ASCII digits
  only, and refuses it with one message form after argparse's `argument
  <option>:`, `<low> to <high>, not '<value>'`, or `>= 0, not '<value>'` for
  a seq. Stricter now: `maity messages --limit`, `maity ticker --limit`,
  `maity placement stop --grace` and `maity uuid -n` no longer take spaces
  around the number, a `+` sign, `_` between digits (`1_0` was 10) or digits
  of other scripts (Arabic-Indic, fullwidth), as `maity chat --limit` already
  did not; `maity chat --after` and `--before` take a seq as `maity messages
  --after` does, so a negative or padded one is refused there too. The texts
  that change: `'x' is not a number` and `1 to 200` (messages and ticker
  `--limit`), `invalid _grace value: 'x'` and `0 to 900 seconds` (`--grace`),
  `'x' is not a whole number` and `must be 1 to 1000, not N` (`uuid -n`),
  `--limit is 1 to 200, not 'x'` (`chat --limit`), `a seq is a whole number
  >= 0, not 'x'` (`--after`, `--before`, `--in-reply-to`), and argparse's
  `invalid int value` (`chat --after`, `--before`). Help texts are unchanged.
