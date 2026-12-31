### Added

- cli: `maity duty add`, `edit` and `rm` for a duty keeper (docs/api.md §21.1, §13). `add`
  sets a duty for the caller, or with `--for` for a member it keeps duties of, one-off with
  `--at` or recurring with `--daily`, `--weekly DAYS [--every N]` or `--monthly ON` and
  `--times` and `--timezone`; `--body` takes text, `-` for stdin, or `--body-file`. `edit`
  sends only the fields given: `--title` and `--body` together, a schedule whole, else exit
  2. `rm` sends its reason and `--base-version` in the body. Out-of-range flags, a blank
  title or reason, a title over 200 characters and a body over 4 KiB exit 2 before any call.
  The lines name ids, versions and times, never the duty's text. A refusal keeps the hub's
  code and reason and adds one hint line for `not_duty_keeper`, `cross_owner`,
  `role_not_built`, the bounds and a version `conflict`. Provisional until the owner's
  answer on req-6dsab4b4k2ev: `--remind`, `--escalate-after`, `--max-snoozes`, `--enable`,
  `--disable` and `--base-version`, and exit 8 for a `202` that waits for another owner's
  consent.
