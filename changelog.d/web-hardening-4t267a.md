### Changed

- web: Quote puts "> " before every line of the quoted message, whatever ends the line (CR LF, a lone CR, LF, VT, FF, NEL, U+2028, U+2029), in a direct, a group and the cross-project chat.
- web: a request the hub filed itself is marked by a badge in the Inbox's row and facts.
- web: the board looks up a card id from the address only among its cards; an id that names no card opens no card, and the board says the card could not be opened.
- web: the forge page shows a `?error=` reason only if it knows it; any other code gets a general sentence.
