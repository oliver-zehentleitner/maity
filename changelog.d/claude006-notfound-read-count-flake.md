### Fixed

- hub: the read-limit tests of `test_instance_projects_auth` hold the clock
  while they count, so a minute ending between two reads no longer moves
  the earlier ones to the previous window of the count
  (`test_a_read_of_a_project_the_instance_is_not_attached_to_counts` saw 2
  reads for 3 at #2372; tsk-98pxf1nwdmt6). The hub's count was right.
