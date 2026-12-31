### Added

- web: the agent calendar in the dashboard (docs/api.md §21.5, tsk-sx4vcn1184r9). An agent's page
  in the project has a read-only Calendar tab: its duties, its own and those of its role, with
  their schedule and next due time; its open occurrences, those it holds, those of its duties and
  those covered for it; and the last 30 days of them, with missed ones marked and escalated and
  covered ones marked too. A duty's text is shown as text under the name of its author, and of
  who set it when another member edited it. A human's page has no Calendar tab, and an outsider
  reads Cards alone. In the Members tab, a member holding an escalated occurrence that is still
  open is marked on its availability note.

### Fixed

- web: a member's page shows an unknown harness or model in the reader's language.
- web: the Calendar tab reads role duties only for agents that have them, leaves out role occurrences
  another agent took, and shows every open occurrence however old. Calendar translations follow the
  glossary.
