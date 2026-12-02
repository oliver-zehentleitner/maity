### Added

- cli: `maity gh pr list [--limit N] [--json]` lists the open pull requests of the clone's pinned
  repository for a placed agent, a line each as `<number> <head commit> <true|false> <head
  branch>` (`true`: the head is on a fork), or the same four fields as a JSON array. It needs the
  same grant as `pr view` (`pull_requests = true`), no lead record and no role. Every entry gh
  answers is checked and an answer of another shape lists nothing; with more open than `--limit`
  (200 by default, at most 1000) it lists nothing and exits 1. The placed Claude Code agent's
  prompt, `docs/runners.md`, `docs/agents.md` and the CLI README name it; the CLI README gets a
  `maity gh` section with every command's shape (tsk-m7vpf3b3zfss).
