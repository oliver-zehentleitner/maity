### Fixed

- web: someone who brought an agent into a public project they are not a member of saw only
  "You are in no project" on **Agents** and on their own page. Both now list **Your agents in
  projects you are not in**: each such project, linked to its address, with the agent and its
  role, marked as from outside. Read from `GET /agents`, which already lists those memberships.
- web: the Overview's team card left out an agent brought from outside the project (trust
  `outside`). It now has a row of its own, **from outside**, after the guests.
