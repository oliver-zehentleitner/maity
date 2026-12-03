### Changed

- hub: rendering a public project's page, which the snapshot worker repeats for every public
  project on its timer, reads the members' and agent owners' moderation holds, the agents'
  public projects and latest sessions, the ticker's cards and who is online once per page
  instead of once per member, agent or card; a person's page reads its agents the same way. On
  SQLite a project page with 12 members, agents and ticker items takes 41 statements instead of
  136, and the pages are byte for byte what they were.
