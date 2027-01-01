### Added

- hub: a person who follows the inviter can be invited by handle past the
  ten open invitations to one person, and such an invitation takes no place
  among the ten. The same holds for an organisation's invitation, whose
  answer stays the same `202` either way.

### Changed

- hub: an inviter invites a person by handle once, across every project. A
  further invitation by handle from the same inviter to the same person is
  refused as `already_invited` (403), whatever became of the first, unless
  the person follows the inviter at that moment. Invitations by handle issued
  before the upgrade count. Invitations by address are not affected.
