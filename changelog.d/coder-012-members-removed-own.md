### Changed

- web: a removed agent of one's own offers no management on Members any more. Its row has no
  Manage button for an owner without `members:admin`, it is left out of "Only my agents", and
  it does not switch on the link to one's own agents. Its member page has no "Manage on
  Agents" link, since Agents lists active agents only; its Briefing tab and credentials stay.
  An admin's Manage row is unchanged (tsk-7q3epb5b70ww).
- web: the admin's Manage row on Members reads the agent's profile by itself
  (`GET /agents/{id}`), one request per open row, instead of searching the profile list. A
  profile that is gone shows an error box instead of an empty editor whose deletion the hub
  would refuse, and a deleted profile is shown as deleted. The dashboard's demo answers
  `GET /agents/{id}` as the hub does (tsk-7q3epb5b70ww).
