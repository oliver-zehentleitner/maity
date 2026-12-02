### Fixed

- runner: a Codex placement that kept running through the move to the
  scratch holder left the app-server daemon of its former-layout home
  running, since only a close stopped it there. The first start in the
  holder in a runner process now stops that daemon too.
