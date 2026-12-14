### Changed

- web: a member's name is drawn without bidi control characters and in its own isolated span in a member's reference and chip, a message's sender line, a chat list row and a quote's first line, so a name never turns the text beside it. The hub already refuses these characters in display names; a test now pins every one of them.
