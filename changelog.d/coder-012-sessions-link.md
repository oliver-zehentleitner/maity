### Fixed

- hub: the sessions link in the sign-in mail, in a sign-in listed in a
  digest, in the notice to the old address when the sign-in address
  changes or is removed, and in the mail that confirms an account's
  deletion leads to the sessions page's current address,
  `/account/security/sessions`, not the address from before the account's
  tabs. The old address still leads there from mails already sent.
- hub: the export link in the mail that confirms an account's deletion,
  and on the confirmation page, leads to Security → Your data
  (`/account/security/data`), where the export is, instead of Profile.
- docs: `docs/api.md` names the sessions page Security → Sessions, where
  it is, not Profile → Sessions.
