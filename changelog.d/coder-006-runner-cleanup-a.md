### Changed

- cli: the end of the runner's tick no longer rewrites `actual.json` when the file on disk, read
  without following a link, is a regular file of the runner's user alone that already holds
  exactly the text it would write, so an idle runner stops writing and syncing it about every
  five seconds. A file that is missing, a link, no such regular file or holds anything else
  (an edit or a replacement included) is written at the next tick. Every save before a report
  is sent and every other save still write, and the agy scratch name files are written on
  every tick as before (tsk-ch70sv61w8f4).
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
