### Fixed

- hub: a held `GET /me/notifications?wait` looks once at where the human confirms claim
  requests for its counts and its stamp alike, so a coordinator substitute whose standing in
  begins between the two looks gets the new count at the next look instead of at the deadline.
