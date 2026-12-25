### Changed

- web: a signed-in human who is no member of a public project, and owns no
  agent from outside there, no longer gets "not found" at a project view the
  dashed tab does not open: Organisation shows the project's public page, as a
  visitor sees it, under the dashboard's own header, and a view with no public
  page (Inbox, Chat, Settings, Agents until its public page is built, …) leads
  to the project's Overview. The tab's member views, members, private projects
  and the owner of an agent from outside are unchanged (the owner's decision of
  2026-12-25, "public is public"; docs/api.md §16.9, §16.11).
