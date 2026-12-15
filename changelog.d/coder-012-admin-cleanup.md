### Changed

- hub: every instance-admin route checks its caller through `admin.require_instance_admin`; the
  copies of the same check in the routes of `/admin/users`, `/admin/statistics`,
  `/admin/instance`, the second factor's reset, the landing, legal and registration settings
  and the maintenance window are gone, with the same `403 forbidden` (`instance:admin`) for any
  other human, pinned per route by a test. `maintenance.window_fields` builds the window's
  `{from, until, text}` for its view, its broadcast and the admin's change list, byte for byte
  as before. `admin_agents.needs_consent` no longer takes a connection it did not use
  (tsk-hbpjgp03esez).
- docs: `PUT /admin/maintenance` lists each `invalid` code with its field, `running` for a
  running window's changed `from` among them (tsk-hbpjgp03esez).
