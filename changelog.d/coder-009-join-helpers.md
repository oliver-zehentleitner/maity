### Changed

- hub: internal clean-up with no change in behaviour (tsk-hz5nkwyn9sj9): a handle rename, a
  project's name change and an organisation's invitations count their rows by one rule
  (`ratelimit.refuse_if_full`); registration and an organisation's creation ask
  `handles.ensure_free` (registration through `handles.refusal`) and every module checks the
  handle's syntax with `handles.FORMAT`, compiled once from `models.HANDLE_PATTERN`; an
  organisation's invitation files its request through the one insert of a personal request
  between humans (`routes.requests.file_human_to_human`), which `file_to_human_outside` uses
  too; the human admin team of a project (no proxy) is one query (`access.admin_humans`) for an
  invitation's events, a seat's reset and a jour fixe answer's readers; the display-name rule is
  `plain_text.display_name_ok`; an invitation's "not ended" SQL and the invitee's answer
  predicate (`proposals.the_invitee`) are written once.
