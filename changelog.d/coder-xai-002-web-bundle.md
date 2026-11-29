### Security

- web: `safeUrl` refuses a URL with a backslash anywhere in it, as the hub's
  website check and KtW do: a browser reads `\` as `/`, so the link would go
  to another host than it reads.
- web: the language picker loads a catalog's script only for a language of
  the list (`de-AT` as `de`); a raw tag never names a script.
