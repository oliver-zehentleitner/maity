### Changed

- hub: the 409 `project_closed` is built in one place (`errors.project_closed`, with the check
  `errors.require_open` and, for a site that raises its own subclass, `errors.project_closed_message`);
  every site that built it by hand uses it: attachments, group chats, invitations, placements, the jour
  fixe's rounds and the routes of attachments, board, invitations, restricted texts and tasks. Every
  answer keeps its status, code and message (docs/api.md §1.3, tsk-p3a14j8p1rg9).
