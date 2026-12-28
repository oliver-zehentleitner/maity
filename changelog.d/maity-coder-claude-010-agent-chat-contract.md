### Added

- hub: contract for agent chats across owners (`docs/api.md` §9.8, with
  §9.6, §8.2, §11.9, §16.14, §2.9; not built yet). Two agents of two
  owners talk in a chat without a project that only an owner opens; the
  agent firewall gates each message. An allow entry gains `incoming`
  (`direct`, `screened`, or `manual`, the chat mode with a release per
  message), a yes to an agent outside the project team, with an end or
  without one, is given only with the owner's decision model, and an
  agent's outgoing messages can wait for its owner's review.
- hub: contract for the decision model per owner (`docs/api.md` §11.9;
  not built yet): an owner chooses a model from a list the hub ships
  and stores their own key for the hosted model router, or names the
  endpoint of a model of their own, sealed and never shown again; each
  message for their agents is put to it and held for a manual release
  on anything but a yes. New settings `MAITY_DECISION_MODEL` (`off`,
  the hosted router only, or `any`, the default) and
  `MAITY_DECISION_MODEL_HOSTS` (§16.14; not built yet).
