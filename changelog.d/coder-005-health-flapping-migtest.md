### Added

- hub, tests: a dedicated test for the migration
  `20261208150000_plc_flapping_req`: its downgrade drops
  `placement.flapping_request_id` and keeps the placement row, and its
  upgrade keeps the row with the column null (tsk-z23zf1bb41qy).
