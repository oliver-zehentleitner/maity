### Changed

- web: a direct and a group chat open in one conversation pane (`js/conversation-pane.js`,
  tsk-34fdjvqh5fna); where the two behaved differently, one way now holds for both:
  - after **Show earlier messages** in a direct chat the focus goes to the new button, or to the
    list once nothing earlier is left, as in a group chat, instead of falling to the page;
  - **Remove** in a group chat puts the tombstone in place, keeps the other messages and the
    reader's place, takes the focus to the status line and reads the list again; a removal from
    the feed or from a refresh on Chats is put in place too, instead of the whole list drawn anew;
  - **Quote** in a group chat reads the mention hint again at once and puts the caret at the end;
  - a half-typed Disagree sentence in a direct chat survives the list being drawn again (older
    messages read, the oldest let go);
  - the first message in an empty group chat takes the empty line's place rather than the list
    being drawn anew.
  The cross-project chat is unchanged; it joins the pane later.
