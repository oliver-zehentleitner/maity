### Security

- web: `safeUrl` refuses a URL with a backslash anywhere in it, as the hub's
  website check and KtW do: a browser reads `\` as `/`, so the link would go
  to another host than it reads.
- web: the language picker loads a catalog's script only for a language of
  the list (`de-AT` as `de`); a raw tag never names a script.
- web: a card's link and a person's website or network link with a hidden
  character (any control or format character, as the hub refuses them) is
  shown as text instead of leaving the whole view undrawn.
- web: an address whose project segments are `.`, `..` or hold an encoded
  slash is "not found", and the API path of a project is built only from two
  plain segments, so a crafted link cannot point the dashboard's reads at
  another hub path.
