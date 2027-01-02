### Fixed

- hub: a forge answer that says few reads are left but names no usable reset window holds
  the source for the usual fallback interval once, and reads go on after it; such a count
  is no longer kept or shared between replicas. A newer reset window no longer inherits the
  count of the window before it when its answer carries none. A shared count without a
  window no longer changes the count of a window a replica or the shared row holds (§11.4
  **Rate limits**).
- hub: a Keep the Why read that outlasts the installation standing in for the lookup answers
  `ktw_unavailable` with `forge_unavailable` (503) on the export and bodies views too, to
  every reader, as the Why view already did, instead of `probe_not_configured` (§11.5).
