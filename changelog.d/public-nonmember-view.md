### Changed

- web: a signed-in human who is no member of a public project no longer gets
  "not found" at a project view the dashed tab does not open: Organisation
  shows the project's public page, as a visitor sees it, under the dashboard's
  own header, and a view with no public page (Inbox, Chat, Settings, Agents
  until its public page is built, …) leads to the project's Overview. The
  owner of an agent from outside keeps their own views (Inbox, Agents, Managed
  agents, Chat) and gets the same at every other view. The tab's member views,
  members and private projects are unchanged (the owner's decision of
  2026-12-25, "public is public"; docs/api.md §16.9, §16.11).
