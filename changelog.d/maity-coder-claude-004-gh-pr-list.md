### Added

- cli: `maity gh pr list [--limit N] [--json]` lists the open pull requests of the clone's pinned
  repository for a placed agent, a line each as `<number> <head commit> <true|false> <head
  branch>` (`true`: the head is on a fork), or the same four fields as a JSON array. It needs the
  same grant as `pr view` (`pull_requests = true`), no lead record and no role. Every entry gh
  answers is checked, the head branch by git's rules for a branch name (as `git check-ref-format
  --branch`) with printable characters only, and an answer of another shape lists nothing; with
  more open than `--limit` (200 by default, at most 1000) it lists nothing and exits 1. The start
  prompt of every placed agent with pull requests (Claude Code, opencode, agy; Codex gets none),
  `docs/runners.md`, `docs/agents.md` and the CLI README name it; the CLI README gets a
  `maity gh` section with every command's shape (tsk-m7vpf3b3zfss).
