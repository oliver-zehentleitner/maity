### Added

- docs: contract for what a contact allows (§6.29), not built yet:
  `links_visible: friends` admits the person's own contacts (§16.9,
  §6.27, §6.2); a project's invitation by handle reaches a person once
  (`already_invited`), three reporters in 30 days pause an inviter
  (`invitations_paused`), and an invitee's contacts are exempt from both
  and from the ten open invitations, an organisation's invitations from
  the ten too (§3.4, §6.26); an invitation is a report target, which
  declines it, with a "Report as spam" link in its mail and the page
  `/mail/report-invitation/{token}` (§16.8, §18.5, §18.6); a report of
  an invitation from a contact asks `unfollow_after_report` instead of
  ending the contact (§7); export and deletion follow (§2.9). The
  review requirement's `review_outside_from: contacts` reads the union
  of the owners' contacts.
