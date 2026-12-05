### Changed

- web: internal clean-up with no change in behaviour (tsk-j58bws3b3e8e): the reporting-line
  circle check, the boss options' names and the consent answer are one helper each in
  `js/trust.js` for Team's Manage, an owner's Reports to and the join panel; the presence words
  of Team, a member's page and an agent's credentials are one table in `js/presence.js`; a
  member's page draws its tabs with `M.tabBar`; the chat link of a project read on /agents and
  /invite is `M.projectChatLink`. The Agents pages, the inbox and the join panel no longer filter
  `GET /agents` again by owner and deletion, which the hub already does, and the fixture hub
  lists only the caller's profiles as the hub does. Unused code is gone from the Agents page and
  `M.org`.
