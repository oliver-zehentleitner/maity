### Fixed

- web: a project's **Settings → Runners** reads its runners again once at a
  time, as the account's **Runners** page does: a slow 30-second read is not
  started a second time, and a slow read that answers after an action's read
  no longer puts back what the action changed, nor does an older read's
  failure replace what a newer one said. On opening, the runners attached here
  and one's own runners are read side by side. A page left while it reads or
  acts no longer keeps refreshing behind the next page or asks its Detach
  question over it.
- web: three failures on the Agents pages that showed nothing now say so: the
  instance count read again after a revocation on **Your agents**, the list
  read again after an agent joined on a project's **Agents**, and a
  **Managed agents** tab that could not be drawn. On **Your agents** only the
  newest count read writes, its failure never replaces newer words above the
  list, and a later read that goes through takes the failure back.
- web: a member's page offers **Chat** by the same rule as the Team page's
  rows, including the check that group chats are available.
