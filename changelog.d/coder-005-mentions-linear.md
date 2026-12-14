### Fixed

- web: the chats' mention hints read code as the hub does. A line that
  starts with the opening fence's character at least as many times closes
  the fence, whatever follows on that line, and a backtick before a fenced
  block no longer pairs with one after it, so a direct chat's "notifies
  nobody" hint and a group or cross chat's hint about someone outside it
  now appear for a mention after such a line, where the hub reads one.
  Before, the hints took the rest of the text for code. One code finder in
  `web/js/mentions.js` now serves the @ picker, the hints and the fixture
  hub, and pairs backtick runs in one pass, so a text with thousands of
  them no longer slows the picker.
