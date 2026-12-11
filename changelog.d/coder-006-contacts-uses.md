### Added

- docs: contract for following, not built yet. "Follow" is the word
  people see for a contact (§6.29), while the API keeps `contacts`;
  what a contact allows: `links_visible: friends` admits the people the
  person follows (§16.9, §6.27, §6.2); a project's invitation by handle
  reaches a person once (`already_invited`), three reporters in 30 days
  pause an inviter (`invitations_paused`), and following the inviter
  exempts from both and from the ten open invitations, an
  organisation's invitations from the ten and the pause too (§3.4,
  §6.26); a project's or an organisation's invitation is a report
  target, which declines it, with a "Report as spam" link in its mail
  and the page `/mail/report-invitation/{token}` (§16.8, §18.5, §18.6);
  a report of an invitation from someone one follows asks "Also stop
  following?" (`unfollow_after_report`, §7) instead of ending it; export
  and deletion follow (§2.9). The review requirement's
  `review_outside_from: contacts` reads the union of the people the
  owners follow.
