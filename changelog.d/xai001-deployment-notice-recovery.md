### Changed

- hub: a deployment webhook delivery that finds the probe queue full is now kept in that process
  (at most 16 per project and 256 projects, oldest dropped first, with a generation per id so a
  repeat delivery during an in-flight read lets nothing go) and read in the next merge round
  before that project's merge scan through the same source choice, shares, outage scope and
  per-project error boundary, let go only on a definitive outcome or a vanished project (a pod
  without the merge-round claim reads its own kept deployments through the same path with scans
  left out) (docs/api.md §17.4, §11.4).
- hub: a deployment's read, queued or kept, is held to the repository the project had when the
  delivery came, and reads and announces nothing once the project has another repository or
  none. A GitHub `deployment_status` delivery for a project without a repository is ignored, as
  a GitLab one already was (§17.4).
