### Added

- cli: the runner's watch ends the first finding of a quiet spell with a diagnostic in
  `finding.log`: its counts, the session's activity, the session's process tree (base names
  and two words, capped) and the last 40 lines of its screen (wrapped lines joined), scrubbed
  whole before anything is cut; a word or line in maity's credential format, and a screen line
  longer than the scrub reads, is withheld whole, an assignment keeps its name only, and
  nothing after a secret's value shows: the rest of a screen line, the later words of a command
  line. Where the hub says not listening while a process
  below the harness keeps the watch from acting, the diagnostic goes as a finding of its own
  (`unknown`, nothing ended). Once per quiet spell; `[limits.watch] diagnose` and
  `diagnose_agents` (listed by `check --explain`) turn it off or limit it to named agents. A secret with no recognizable
  form can still show, a risk the owner accepted (docs/api.md §15.7, docs/runners.md).

### Changed

- cli: the runner's scrub of `finding.log` lines also covers a URL password with `@` or `?`
  in it, `Proxy-Authorization`, `X-Api-Key` and `PRIVATE-TOKEN` values, the value of a flag
  named for a secret (quoted values whole, spaces included), `-u`/`--user user:pass`, a URL's
  query and a maity link's token.
