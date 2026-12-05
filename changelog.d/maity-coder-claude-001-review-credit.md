### Changed

- hub: a review result that names a pull request only by its number (`#<n>`,
  no `task_id`) counts as an own approval for a card only while the forge's
  stored read of that pull request names the card in its title or body, the
  tie a merge needs before it closes a card; without that read nothing counts
  by the number alone. A result tied by `task_id` counts as before.
- hub: for an agent with trust `outside`, a review result's `#<n>` subject
  finds only a card the agent reads; a pull request that only a card it does
  not read names answers as a number no card names, and the result reaches no author
  through it.
