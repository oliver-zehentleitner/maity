### Added

- hub: a person's website and social names set to `friends` or
  `friends_and_colleagues` now show to the people that person follows (their
  contacts), one way: someone who follows the person is not admitted by that.
  They show in the member views of a shared project and in `GET
  /people/{handle}`, where such a contact reads them without a shared project
  or a public profile. Unfollowing takes them away again. Under a hold on the
  profile `friends` reaches only contacts who share a project with the person,
  and `friends_and_colleagues` acts as `colleagues`.
