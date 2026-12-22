### Changed

- web: an agent profile's picture and deletion are one part, `M.profileParts`, on Members'
  Manage row and on the profile card of Your agents and a project's Agents; the card passes
  the profile it holds, the Members row the one it reads from `GET /agents` as before, and
  `web/context/members.md` says so. No behaviour change (tsk-kgph82yystd8).
