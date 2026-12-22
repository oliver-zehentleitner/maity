### Changed

- hub: a card's `area` with a path segment that starts with two dots (`..x`, `a/..x`) is now
  refused with `invalid_path`, as a member's `areas` and an expert's `expert_sources` already
  were; one check (`areas.area_ok`) serves all three, and it now refuses such a segment
  anywhere in the path, not only at its start (`a/..x`), for members and experts too. The
  check is made on write: a card whose stored area already has such a segment stays readable
  and listable, and an edit that does not touch its area goes through (tsk-12ar0qkfg95p).
