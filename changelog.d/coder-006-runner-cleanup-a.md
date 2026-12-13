### Changed

- cli: the runner's tick no longer rewrites `actual.json` and the agy scratch name files when
  their text is what it last wrote and the file on disk is still that write (same inode, size
  and modification time), so an idle runner stops writing and syncing them about every five
  seconds. The first save after a start, every save before a report is sent and every other
  save still write; a file removed or replaced since is written again at the next tick
  (tsk-ch70sv61w8f4).
- cli: reading the loop's `limit.json` or activity file takes a failed or timed-out read and
  output that is no UTF-8, no JSON or nested too deep as nothing, as before; any other
  exception there is no longer read as "no exit code" and goes to the tick's error log
  (tsk-ch70sv61w8f4).

### Removed

- cli: runner code nothing used, or only tests: `Supervisor.advertised_running`,
  `Supervisor.agent_path()`, `Supervisor.as_user`, `tmux.attach_hint` (`Target.attach_hint`
  stays), `Tmux.type_line`, `Tmux.environment_of`, `operate.not_inspectable` (callers use
  `clonecheck.not_inspectable`), `clonecheck.config_names` and the `running` parameter of
  `capabilities.build`, which no caller passed (tsk-ch70sv61w8f4).
