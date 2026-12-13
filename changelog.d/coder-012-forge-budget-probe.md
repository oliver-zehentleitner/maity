### Changed

- hub: a ref the forge does not have, read through an owner's grant, keeps the project's
  chosen reader; only the repository itself not found chooses the source again.
- hub: the GitHub App's OAuth code exchange counts against a budget of the App's client of
  its own, which a refusal that names a wait holds.
- hub: `GET …/probe` stores a ref the forge does not have only when the project's own reads
  (a report, the release, a card link) have an observation of it; any other such answer is
  kept in the hub process for at most 10 minutes and a bounded number of them, where it
  answers the cache, the forced read's 30 seconds and `details.last`.
- hub: the probe's queue holds each job once and at most 1000 of them: the deliveries naming
  merges of one project wait as one scan, each delivery's id still on the merge it named
  (up to 64), those of one deployment as one read; a job that finds the queue full is left
  to the probe's interval.
- hub: a probe round leaves out only the projects of a source whose budget is spent, or
  whose reads took a minute of the round, instead of ending the round; the rounds come at
  their interval whatever one source's reset says. A read GitHub does not answer still ends
  the round.
