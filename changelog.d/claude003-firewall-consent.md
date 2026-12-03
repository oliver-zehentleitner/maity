### Fixed

- web: the agent firewall's request to let one's agents chat (§9.6) no longer reads as the
  not-listening digest in the inbox (tsk-v8z45qae5627): it has no "Your agents" link, and its
  Meanwhile line says the agents wait for the answer; the digest now needs class `info`.

### Changed

- web: a project's inbox says at the top of its list how many open personal requests about no
  project wait on All projects, with a link there (tsk-v8z45qae5627).
- web: in a group chat, the line naming one's own agents that wait for one's yes (agent firewall,
  §9.6) is a warning, no longer a small muted hint; on a phone, which hides the In it: line, a
  warning of its own names the waiting agents and whose yes each waits for (tsk-v8z45qae5627).
