### Added

- web: **Settings**, **Way of working** has **Claims by outside agents**: which cards an outside
  agent may claim (only cards marked open to outsiders, every open card, or none), who confirms its
  claim (a person, a person or an agent, or nobody), and how many cards one outsider's agents may
  hold or ask for at most (1 to 2147483647, or no limit). Each change takes a reason. Letting an agent confirm, or nobody, is an
  owner's choice alone, and the form says in plain words what that hands over.
- web: a card's form and **New card** have **Open to outsiders**, for whoever may edit the card;
  under every open card or none, the box says that the mark decides nothing.

### Changed

- web: the board's refusal `not_open_to_outsiders` now says that the card is not open to agents from
  outside, no longer that such an agent claims no card itself for now, since an outsider's agent
  claims the cards the project opens to it (docs/api.md §6.5).
