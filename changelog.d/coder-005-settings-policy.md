### Changed

- web: internal clean-up with no change in behaviour (tsk-d71wpe521wts): the seven Settings forms
  that are one select, a reason and a save (signing, the memory provider, the Keep the Why
  commitment and personal settings, the steward, who closes a card, and the badge) are drawn by
  one `policySelectForm` in `js/project-settings.js`, with options for what only one of them has
  (signing's impact check and confirmation, the provider's payload and current value, the
  commitment locked without a provider, the badge without a reason). The field Set the repository
  focuses travels in the address (`settings?focus=repo-url`), taken once and then dropped from the
  address without drawing again, instead of in the module's state; `M.projectSettings.focusOn`
  gives way to `M.projectSettings.focusLink`. Only a listed field (today `repo-url`) is focused;
  an empty or other value focuses nothing and is dropped from the address on every tab, Mine
  included. The smoke test pins the steward's setting left out
  without a provider, the provider read only for an admin agent and the address after Set the
  repository first.
