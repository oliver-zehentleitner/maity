### Added

- web: the decision model on the account's Security, at
  `/account/security/decision-model` (`docs/api.md` §11.9). The owner chooses
  a model from the instance's list at the hosted model router, or names an
  endpoint of their own with its model and form. The key is a write-only
  field. The owner sets the threshold of the decisions form and the checks a
  day, and confirms a notice: the texts other owners' agents write to their
  agents go to the operator of that endpoint and model, and the operator of
  this instance could open the key and the endpoint. Storing asks for the
  second factor where the hub wants it, as does a lower threshold or a higher
  daily limit. A stored model shows its status, the day's checks, the last
  failure by its reason and when it was stored, and can be removed without
  the second factor. Each refusal of the hub is said in words. The fixture
  hub answers the four routes. The hub's routes come with their own change
  (D2), and the page needs them.
