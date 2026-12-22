### Removed

- hub: the read-time fallback for an isolation made before `isolated_from_seq` (2026-10-31):
  a hiding lift no longer derives the window's start from `isolated_since`
  (tsk-sjc0j9brewh9).
- hub: the read-time fallback for another owner's agent change request filed before its
  stored `canonical` and `sha256` (2026-11-05): `agent_change` on the request read lists the
  stored fields only, and no longer hashes on read (tsk-sjc0j9brewh9).
