### Changed

- runner: the workspaces root as the agents' side names it (resolved here, as given on an ssh
  host) is built in one place, `workspace.agents_root`, instead of inline at fourteen places; the
  scratch, the clone path, the password holder and the sandbox deny lists name the same root as
  before, and tests pin a linked local root and an ssh root for each caller (tsk-ev3tbfynctj9).
