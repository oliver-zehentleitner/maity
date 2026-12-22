### Changed

- web: a member's name is drawn without bidi control characters and in its own isolated span in a member's reference and chip, a message's sender line, a chat list row and a quote's first line, so a name never turns the text beside it. The hub already refuses these characters in display names; a test now pins every one of them.
- web: a chat list row's pin button names its chat without bidi control characters, and the heading of an open group chat or cross-project chat draws its title without them, in its own isolated span.
- hub: a group chat's or cross-project chat's title is one line of plain text, as a name is. A title given or changed with a control character or a bidi control character is refused as control_character; a title stored before stays as it is.
