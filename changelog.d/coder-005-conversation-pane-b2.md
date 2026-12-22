### Changed

- web: the cross-project chat on Chats opens in the same conversation pane as a direct and a
  group chat (`js/conversation-pane.js`, tsk-x7x3t27dy1zy), and behaves as they do:
  - past 300 messages drawn at the newest, the newest 100 stay and the older ones are offered
    with **Show earlier messages**, instead of every message being kept;
  - **Remove** puts the tombstone in place, keeps the other messages and the reader's place,
    takes the focus to the status line and reads the list again; a removal made elsewhere is put
    in place on the next refresh too, instead of the whole list drawn anew;
  - **Quote** reads the mention hint again at once and puts the caret at the end;
  - an address with `#seq-<n>` opens the chat at that message, reading older pages until it is
    drawn.
