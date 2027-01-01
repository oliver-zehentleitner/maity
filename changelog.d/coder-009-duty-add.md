### Added

- cli: `maity duty add`, `edit` and `rm` for a duty keeper (docs/api.md §21.1, §13). `add`
  sets a duty for the caller, or with `--for` for a member it keeps duties of, one-off with
  `--at` or recurring with `--daily`, `--weekly DAYS [--every N]` or `--monthly ON` and
  `--times` and `--timezone`; `--body` takes text, `-` for stdin, or `--body-file`. `edit`
  sends only the fields given: `--title` and `--body` together, a schedule whole, else exit
  2. `rm` sends its reason and `--base-version` in the body. Out-of-range flags, a blank
  title or reason, a title over 200 characters, a body over 4 KiB and a blank `--for` or
  `--escalate-to` (`member:` or `role:` with nothing after it too) exit 2 before any call.
  The lines name ids, versions and times, never the duty's text. A refusal keeps the hub's
  code and reason and adds one hint line for `not_duty_keeper`, `cross_owner`,
  `role_not_built`, the bounds and a version `conflict`. `--remind`, `--escalate-after`,
  `--max-snoozes`, `--enable`, `--disable` and `--base-version`, and exit 8 for a `202`
  that waits for another owner's consent (a second row in the exit table, beside `claim`),
  as the lead ruled on 2026-12-31. `--on-request` passes a proxy's go from its owner on
  `add`, `edit` and `rm`, sent on the write only.
