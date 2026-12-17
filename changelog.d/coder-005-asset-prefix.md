### Changed

- hub: the dashboard's asset directories (`brand`, `css`, `js`, `vendor`) are named once
  (`asset_dirs.ASSET_DIRS`), and the compression middleware's own-encoding list and the
  middleware's cacheable dashboard paths are derived from it; the landing files' patterns in the
  middleware and `robots.txt` come from `landing_files.PREFIX`. The same paths are compressed or
  left alone and get the same `Cache-Control` as before, held by a test per path class. The
  serving notes now list `/api/v1/bootstrap` among the answers never compressed, and the
  second-factor notes say the wrong codes of a session are counted over the longest session's
  life, 15 minutes, not five (tsk-dr68ad0te5r9).
