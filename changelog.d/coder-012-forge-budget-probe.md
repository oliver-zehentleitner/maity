### Changed

- hub: a ref the forge does not have, read through an owner's grant, keeps the project's
  chosen reader; only the repository itself not found chooses the source again.
- hub: the GitHub App's OAuth code exchange counts against a budget of the App's client of
  its own, which a refusal that names a wait holds.
- hub: `GET …/probe` stores a ref the forge does not have only when the project's own reads
  (a report, the release, a card link) have an observation of it; any other such answer is
  kept in the hub process for at most 10 minutes and a bounded number of them, where it
  answers the reader's cache, the forced read's 30 seconds and `details.last`. The project's
  own reads always read the forge and store what it says.
- hub: the probe's queue holds each job once and at most 1000 of them: the deliveries naming
  merges of one project wait as one scan, each delivery's id still on the merge it named
  (up to 64), those of one deployment as one read; a job that finds the queue full is left
  to the probe's interval, and a deployment is kept (up to 16 per project) and read by the
  next merge round as part of its project's merge work, let go only once read, covered by
  no source or its project gone.
  The rounds that are due run between two queued jobs, and none starts once the hub stops.
- hub: a probe round leaves out only the projects of a source whose budget is spent, or
  whose reads (choosing its reader included) took a minute of the round; a provider that
  does not answer at all or answers a 5xx (GitHub, or a GitLab host) leaves out only its own
  projects, and any refusal of one grant or read (a 4xx, a GraphQL error) only its project. The choices start at another project each
  round, and a repository off GitHub is chosen when the choices' minute is used. A project's
  card links are read oldest first whatever their kind and stop between two reads when the
  share is used. The rounds come at their interval whatever one source's reset says.
