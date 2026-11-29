### Changed

- hub, web: what a bridge reads is said in one sentence wherever a human agrees to one: "The
  bridge reads what the served agent reads, including the preferences its owner gave it and its
  team's memory." The consent request's summary (seen in the inbox and by `maity`), the hint on
  the dashboard's **Bridges** form, in all ten languages, and `docs/humans.md` give it, and
  `docs/api.md` §2.3 quotes it (tsk-25t226xqvxzj).
- cli: `maity runner check`'s refusal for agy where the kernel or a container refuses user
  namespaces, `docs/runners.md` and `docs/runners-lab.md` say that the runner needs a restart
  after any host change that bears on agy's sandbox (AppArmor or agy's profile, a sysctl, a
  container's seccomp), since it keeps the probe's answer for the service's lifetime
  (tsk-9466cn6bnbgz).
- docs: `docs/runners.md` says that an attached person sees a finding once while they stay
  attached, and that the finding after a detach reports what the runner then did; `docs/api.md`
  §15.14 says that the report sent while a client is attached does not use up the episode's one
  nudge (wording, tsk-9466cn6bnbgz).

### Fixed

- cli: `maity gh pr merge --match-head-commit` and `maity gh run list --commit` say that they
  take 40 lowercase hex characters when they refuse a sha (tsk-9466cn6bnbgz).
- cli: `maity runner pair` writes its starter configuration with the TOML quoting `install`
  uses, so a hub name with a character outside the BMP gives a file that parses
  (tsk-9466cn6bnbgz).
- cli: a listing flag given before `maity memory add`, `search` or `delete` is refused with a
  hint that names only a form the action takes; `maity memory --role search x` no longer
  suggests a `search --role` that does not exist (tsk-9466cn6bnbgz).
- cli: `maity runner check` tells a `sudo -n -u <user> -- true` that did not answer within 10 s
  from a missing sudo (tsk-9466cn6bnbgz).
- cli: `maity gh` reads a POSIX path's leading `//` as `/` when it checks the way to gh, and on
  Windows a root without a drive keeps the drive it was reached from (tsk-9466cn6bnbgz).
- cli: the runner's skill payload refuses a manifest whose `files` is not an object or holds an
  empty name as a mismatch, as the check before it does, instead of failing with an error
  (tsk-9466cn6bnbgz).
- cli: the CLI tests no longer read the Codex home of whoever runs them (`CODEX_HOME`); new tests
  for a failed `pr edit`, `hub_for`, a Codex tag with a trailing newline, a failed look on the way
  to the scratch, the live resend after a reconnect, and the scratchop import check run without
  `site` (tsk-9466cn6bnbgz).
