### Fixed

- web: the owner of an agent from outside opens its direct chat in the
  project's dashed tab (`/<owner>/<slug>/chat/<agent>`) also once the
  project is no longer public: the chat is made from its item of
  `GET /me/conversations`, as Chats does, instead of a load error; the
  tab's other views stay not found (tsk-ckz2acstt3gz).
