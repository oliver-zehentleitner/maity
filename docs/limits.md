# Limits

Every limit, time window, lifetime, rate limit and size that Maity enforces, once each. An entry gives the rule, its value in the code, who can change it and how, why it has that value where a reason is recorded, where the code defines it, and where the contract ([`api.md`](api.md)) defines it.

How to read an entry:

- **Value** is what the code enforces. Where a setting exists, it is the default.
- **Change** names the setting and who sets it: the operator (the environment of the hub, or the admin area), a project's admin, or the runner's operator. "Fixed" means a constant in the code.
- **Why** gives a reason only where one is recorded: in the project's context entries, in the contract, or in a comment in the code. Where a source gives the reason for the rule but not for its number, the entry says so. "Reason not recorded" means a search of those places found none.
- **Code** is a path in the repository and the name defined there.
- **Contract** is the section of `docs/api.md`. "Not in the contract" marks a number of the command line client or the runner, which the API contract does not cover.

## Sign-in and sessions

### Session idle time

- **Rule:** a browser session ends when it has made no call for this long.
- **Value:** 14 days.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/auth/caller.py`, `SESSION_IDLE`.
- **Contract:** §2.1.

### Session longest life

- **Rule:** a browser session ends this long after the sign-in, however much it is used.
- **Value:** 30 days.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/auth/caller.py`, `SESSION_ABSOLUTE`.
- **Contract:** §2.1.

### Ended sessions shown

- **Rule:** the list of your sessions also shows those that ended within this time.
- **Value:** 30 days.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/auth/sessions.py`, `ENDED_SHOWN`.
- **Contract:** §2.6.5.

### Password length

- **Rule:** a password has at least this many characters; there are no composition rules.
- **Value:** 12 characters.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/auth/passwords.py`, `MIN_LENGTH`.
- **Contract:** §2.1.

### Wrong passwords at sign-in

- **Rule:** after this many wrong passwords for one account within the window, further tries are refused until the window has room. A wrong password at a password change, at a fresh proof and at a change of address is counted the same way, each in a count of its own.
- **Value:** 5 in 15 minutes, counted per account and per account and source.
- **Change:** fixed.
- **Why:** the limit hardens the password sign-in; 3 in 15 minutes was proposed and 5 was set (`context/sign-in.md`). The values themselves have no recorded reason.
- **Code:** `hub/src/maity_hub/auth/password_limits.py`, `WRONG`, `WINDOW`, `LOGIN`, `LOGIN_FROM`, `CHANGE`, `REAUTHENTICATE`, `ADDRESS_CHANGE`.
- **Contract:** §2.1.

### Password reset link

- **Rule:** the link mailed for a forgotten password works for this long.
- **Value:** 30 minutes.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/auth/password_resets.py`, `LIFETIME`.
- **Contract:** §2.10.

### Wrong codes at password resets

- **Rule:** this many wrong second-factor codes at resets within the window void every reset link of the account and alert its owner.
- **Value:** 5 in 24 hours.
- **Change:** fixed.
- **Why:** the codes are counted across every reset link of the account, because a few wrong codes on each of several links would never reach a limit per link; the links are voided and the owner alerted, and resets are not refused for the rest of the day, so that someone who reads the mailbox cannot lock the owner out with five wrong codes (`hub/context/auth.md`). The values themselves have no recorded reason.
- **Code:** `hub/src/maity_hub/auth/password_resets.py`, `WRONG_ALARM`, `WRONG_WINDOW`.
- **Contract:** §2.10.

### Wrong second-factor codes per day

- **Rule:** past this many wrong second-factor codes of one person in a UTC day, every code of that person is refused until the day ends or the person opens the mailed link that lifts it.
- **Value:** 50; the setting takes 10 to 10000.
- **Change:** the operator, `MAITY_SECOND_FACTOR_WRONG_PER_DAY`.
- **Why:** the limit of 10 wrong codes in 15 minutes alone lets 960 guesses through in a day (`hub/context/auth.md`). Why 50: reason not recorded.
- **Code:** `hub/src/maity_hub/config.py`, `Settings.second_factor_wrong_per_day`.
- **Contract:** §2.8.6.

### Wrong second-factor codes in one sign-in

- **Rule:** a sign-in's second step takes this many wrong codes; a person's wrong codes are also counted across sign-ins in a short window.
- **Value:** 5 per sign-in; 10 in 15 minutes per person.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/auth/second_factor.py`, `WRONG_PER_SESSION`, `WRONG_BY_HUMAN`.
- **Contract:** §2.8.6.

### Second step of a sign-in

- **Rule:** after the password, the second factor must be given within this time.
- **Value:** 5 minutes.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/auth/second_factor.py`, `SECOND_STEP`.
- **Contract:** §2.8.2.

### Fresh proof before a sensitive step

- **Rule:** a sensitive step (deleting an account or an organisation, for example) asks for the password or the second factor again unless it was given on this session within this time; an account without a password needs a session at least the second value old.
- **Value:** 10 minutes; 24 hours.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/auth/second_factor.py`, `FRESH`, `TRUSTED_AGE`.
- **Contract:** §2.8.4.

### Second-factor reset link

- **Rule:** the link that resets a person's second factor works for the first value; an admin's reason for the reset has at most the second length; and a reset is asked for one person at most the third number of times in the window.
- **Value:** 24 hours; 1024 characters; 3 an hour.
- **Change:** fixed.
- **Why:** the 3 an hour: so that an admin cannot fill a person's mailbox (the comment at the constant). The values themselves have no recorded reason.
- **Code:** `hub/src/maity_hub/auth/second_factor_reset.py`, `LINK_FOR`, `REASON_MAX`, `BY_HUMAN`.
- **Contract:** §2.8.3, §2.8.6. The contract says 3 a day; the code counts 3 in an hour.

### Mail as the second factor

- **Rule:** a code or link sent by mail as the second factor works for the first value; one sign-in is sent at most the second number of mails, and one person the third in the window.
- **Value:** 15 minutes; 3 mails; 10 an hour.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/auth/mail_factor.py`, `LIFETIME`, `PER_SESSION`, `BY_HUMAN`.
- **Contract:** §2.8.6, §2.8.8.

### Sign-in link by mail

- **Rule:** a sign-in link sent by mail works for this long.
- **Value:** 15 minutes.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/auth/email_links.py`, `LIFETIME`.
- **Contract:** §2.6.3.

### Device code

- **Rule:** a code for signing in another device works for this long, and the sign-in must be completed within the second value after the approval.
- **Value:** 5 minutes; 60 seconds.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/auth/device_codes.py`, `LIFETIME`, `COMPLETE_WITHIN`.
- **Contract:** §2.6.2.

### Device code requests

- **Rule:** one person asks for at most the first number of device codes in the window; past the second number of wrong codes across the whole instance in a minute, every redemption is refused for the third value.
- **Value:** 5 in 10 minutes; 60 a minute; 60 seconds.
- **Change:** fixed.
- **Why:** the refusal for everyone is accepted on purpose: a limit per source address alone would let a guess spread over many addresses run (the contract, §2.6.4). The values themselves have no recorded reason.
- **Code:** `hub/src/maity_hub/routes/device_codes.py`, `CODES_BY_HUMAN`, `WRONG_CODES`, `BREAKER_SECONDS`.
- **Contract:** §1.7, §2.6.4.

### Requests for a mailed link

- **Rule:** requests for a sign-in link, for a password reset and for a registration are counted alike, each kind on its own: per source address the first value; per address and source address the second; per address, mails in answer to at most the third number of source networks; and at most the fourth number of mails queued for one address.
- **Value:** 10 an hour; 3 in 15 minutes and 10 a day; 5 networks an hour and 20 a day; 50 mails an hour and 200 a day.
- **Change:** fixed.
- **Why:** the count per address and source keeps requests from elsewhere from using up what a person's own network may ask for, and the places per address are counted in networks so that one network cannot take them all (the contract, §2.6.4). The values themselves have no recorded reason.
- **Code:** `hub/src/maity_hub/auth/single_use.py`, `RequestLimits`, `RECIPIENT_PER_HOUR`, `RECIPIENT_PER_DAY`, `RECIPIENT_MAILS_PER_HOUR`, `RECIPIENT_MAILS_PER_DAY`.
- **Contract:** §1.7, §2.6.4, §2.7.3, §2.10.

### Wrong codes of a mailed sign-in code

- **Rule:** a code mailed for a sign-in takes at most the first number of wrong tries; after the second number of wrong codes of one person in a day, every code still open for that person is void.
- **Value:** 5; 20.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/auth/email_links.py`, `try_code`.
- **Contract:** §2.6.3, §2.6.4.

### Attempts from one source address

- **Rule:** one source address makes at most this many attempts in the window at each of: a sign-in, the redemption of a device code, the return from a sign-in provider, the exchange of a join code, and the pairing of a runner.
- **Value:** 10 a minute each.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/routes/auth.py`, `LOGIN_BY_ADDRESS`; `hub/src/maity_hub/routes/device_codes.py`, `REDEEM_BY_ADDRESS`; `hub/src/maity_hub/routes/oauth.py`, `CALLBACK_BY_ADDRESS`; `hub/src/maity_hub/routes/joins.py`, `EXCHANGE_BY_ADDRESS`; `hub/src/maity_hub/routes/runners.py`, `PAIR_BY_ADDRESS`.
- **Contract:** §2.1, §2.6.4, §2.11, §3.1, §15.2.

### Sign-up draft of a sign-in provider

- **Rule:** the draft that the hub makes when a sign-in provider sends back an identity no account has can be used once, within the first value; one source address reads its draft at most the second number of times in the window, counted apart from sign-in attempts.
- **Value:** 10 minutes; 10 a minute.
- **Change:** fixed.
- **Why:** a draft should not outlive the visit that made it: 10 minutes leave room to fill in four fields, and a person who runs out starts again from the login page (the contract, §2.11.3). The read has a count of its own because loading the page again is no sign-in attempt (the contract, §2.11.7); its value has no recorded reason.
- **Code:** `hub/src/maity_hub/auth/oauth_signups.py`, `LIFETIME`; `hub/src/maity_hub/routes/oauth.py`, `SIGNUP_PAGE_BY_ADDRESS`.
- **Contract:** §2.11.3, §2.11.6, §2.11.7.

### Confirming the address of an account made through a sign-in provider

- **Rule:** an account that a sign-up with a sign-in provider makes under registration `open` gets a deadline the first value after it was made; the link and the code of a confirmation mail work for the second, and never past the deadline; the third number of wrong codes voids both, counted without a time window until a new mail is sent; and one account asks for a new mail at most the fourth number of times in the window. Such an account exists only where the operator has set registration to `open` and switched a provider on; a new instance has registration `closed` and every provider off.
- **Value:** 7 days; 24 hours; 5; 3 a day.
- **Change:** fixed.
- **Why:** a request for a new mail is counted whether a mail goes out or not, so that the count tells nothing about the address (the comment at the constant). The 7 days are recorded as the owner's decision, without a reason (the contract, §2.11.4); the other values have no recorded reason.
- **Code:** `hub/src/maity_hub/unconfirmed.py`, `LIFETIME`, `LINK_FOR`, `WRONG_CODES`, `SENDS_BY_ACCOUNT`.
- **Contract:** §2.11.4, §2.11.7.

### Address confirmations from one source address

- **Rule:** one source address calls the confirmation of such an account's address at most this many times in the window. Every call is counted, with the link's token or with the code, right or wrong, apart from the count of wrong codes above and from sign-in attempts.
- **Value:** 10 a minute.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/routes/me.py`, `CONFIRMS_BY_ADDRESS`.
- **Contract:** §2.11.7.

### End of an account whose address was not confirmed

- **Rule:** the first value before the deadline above, the hub mails a reminder with a new link and code, once, not counted among the mails the account may ask for. An account still unconfirmed at its deadline is deleted with everything it made, by a pass that runs at the second value, so the deletion follows the deadline by up to that long; from the deadline on nothing confirms the address. While an abuse report against the account is open or a moderation hold stands, the pass leaves the account and tries again at each later run.
- **Value:** 24 hours; every hour.
- **Change:** fixed.
- **Why:** a hold or an open report stops the deletion because letting a deadline pass must never erase a record against the account (`context/sign-in.md`). The values themselves have no recorded reason.
- **Code:** `hub/src/maity_hub/unconfirmed_purge.py`, `REMIND_BEFORE`, `sweep`; `hub/src/maity_hub/registration_accounts.py`, `INTERVAL`.
- **Contract:** §2.11.4.

### Confirmation link kept across a sign-in with a provider

- **Rule:** when the link of a confirmation mail is opened signed out and the person signs in with GitHub or GitLab from the login page it led to, the browser tab keeps the link's token for at most this long and uses it once. After that the page that confirms the address asks for the code from the mail instead. A sign-in with the password does not need it, and signing out removes it.
- **Value:** 15 minutes.
- **Change:** fixed.
- **Why:** a sign-in at the provider leaves the page that held the token. The token is kept in the tab, not in a cookie or in storage that outlives the tab, so that it is not sent to the hub with every request and does not stay after the tab is closed (`web/context/account.md`). The value itself has no recorded reason.
- **Code:** `web/js/unconfirmed.js`, `STORED_FOR`.
- **Contract:** §2.11.4.

### Linking a sign-in provider

- **Rule:** a person starts the linking of a sign-in provider to their account at most the first number of times in the window. The flow that a start opens must come back from the provider within the second value and is used once; a sign-in through a provider has a flow of the same life. An account holds at most the third number of identities of each provider, and one account at a provider is linked to at most one account here. The return from the provider counts among [the attempts from one source address](#attempts-from-one-source-address). A link can be started only where the operator has switched a provider on; a new instance has every provider off.
- **Value:** 5 an hour; 10 minutes; 1.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/routes/identities.py`, `LINK_START_BY_HUMAN`; `hub/src/maity_hub/auth/oauth_flows.py`, `LIFETIME`; `hub/src/maity_hub/tables.py`, `uq_sign_in_identity_human_provider`, `uq_sign_in_identity_user`.
- **Contract:** §2.11.2, §2.11.5, §2.11.6, §2.11.7.

### Setting up a second factor

- **Rule:** an enrolment that is not confirmed lapses after the first value; one person starts at most the second number of enrolments in the window; a person gets the third number of recovery codes.
- **Value:** 10 minutes; 5 an hour; 10 codes.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/auth/second_factor.py`, `ENROLMENT`, `ENROLMENTS_BY_HUMAN`, `RECOVERY_CODES`.
- **Contract:** §2.8.1, §2.8.6.

## Joining and credentials

### Join code lifetime

- **Rule:** the token and code of a join line work once and expire.
- **Value:** 15 minutes by default; whoever makes the link may choose 1 minute to 1 hour.
- **Change:** per link, by its creator (`ttl_seconds`).
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/routes/joins.py`, `TTL_DEFAULT`, `TTL_MIN`, `TTL_MAX`.
- **Contract:** §3.1.

### Wrong join codes

- **Rule:** a join link is burned after this many wrong codes; the same holds for a runner's pairing link.
- **Value:** 3.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/routes/joins.py`, `WRONG_CODES_BEFORE_BURN`; `hub/src/maity_hub/routes/runners.py`, `WRONG_CODES_BEFORE_BURN`.
- **Contract:** §3.1, §15.2.

### Joins by an agent from outside

- **Rule:** the joins one outsider may make are counted; in one project an outsider has open at most the number of agents a member may bring plus the third value, and at most the fourth for any one agent.
- **Value:** 10 an hour and 30 a day per outsider; 5 first joins a day in one project; 2 more; 2.
- **Change:** fixed.
- **Why:** the bounds keep what an outsider brings into a project in proportion to what the project lets them bring (`hub/context/joins.md`). The values themselves have no recorded reason.
- **Code:** `hub/src/maity_hub/routes/joins.py`, `OUTSIDER_JOINS_HOUR`, `OUTSIDER_JOINS_DAY`, `OUTSIDER_FIRST_JOINS_DAY`, `OUTSIDER_OPEN_JOINS_EXTRA`, `OUTSIDER_OPEN_JOINS_PER_AGENT`.
- **Contract:** §3.1.

### Runner pairing link

- **Rule:** the link and code that pair a runner work once and expire.
- **Value:** 15 minutes by default; whoever makes the link may choose 1 to 15 minutes.
- **Change:** per link, by its creator (`ttl_seconds`).
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/routes/runners.py`, `TTL_DEFAULT`, `TTL_MIN`, `TTL_MAX`.
- **Contract:** §15.2.

### Signed request: clock and nonce

- **Rule:** a signed request's timestamp may differ from the hub's clock by at most the first value, and its nonce is remembered per credential for the second, so a request cannot be replayed.
- **Value:** 300 seconds; 600 seconds.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/auth/credentials.py`, `TIMESTAMP_WINDOW_SECONDS`, `NONCE_WINDOW_SECONDS`.
- **Contract:** §2.2.

### Revoked credentials listed

- **Rule:** a revoked credential stays in the list of credentials for this long.
- **Value:** 30 days.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/member_views.py`, `REVOKED_LISTED`.
- **Contract:** §10.

## Invitations and organisations

### Invitation lifetime

- **Rule:** an invitation to a project stays open for the time its sender chooses.
- **Value:** 1 day by default; 1 minute to 7 days.
- **Change:** per invitation, by its sender (`ttl_seconds`).
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/invitations.py`, `TTL_DEFAULT`, `TTL_MIN`, `TTL_MAX`.
- **Contract:** §3.4.

### Invitation note

- **Rule:** the optional note on an invitation is plain text of at most this size.
- **Value:** 1 KiB (1024 bytes of UTF-8).
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/invitations.py`, `NOTE_MAX`.
- **Contract:** §3.4.

### Open invitations to one person

- **Rule:** one person can have at most this many invitations open at once, a project's and an organisation's together.
- **Value:** 10.
- **Change:** fixed.
- **Why:** the limit protects the invited person from being flooded, whichever kind of invitation does it (`hub/context/orgs.md`). Why 10: reason not recorded.
- **Code:** `hub/src/maity_hub/invitations.py`, `OPEN_INVITATIONS_PER_INVITEE`.
- **Contract:** §3.4.

### Invitations sent by one project

- **Rule:** one project sends at most this many invitations in the window.
- **Value:** 20 an hour.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/invitations.py`, `PER_PROJECT`.
- **Contract:** §3.4.

### Past invitations listed

- **Rule:** a used, revoked, voided or expired invitation stays in the list for this long.
- **Value:** 30 days.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/invitations.py`, `LISTED_FOR`.
- **Contract:** §3.4.

### Organisation invitation

- **Rule:** an invitation into an organisation stays open for this long, and one organisation sends at most the second value.
- **Value:** 14 days; 20 in 24 hours.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/org_invitations.py`, `LIFETIME`, `PER_DAY`.
- **Contract:** §6.26.

## Messages, mentions and chats

### Mentions in one text

- **Rule:** one text field may mention at most this many distinct members, in at most this many occurrences.
- **Value:** 10 members; 50 occurrences.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/mentions.py`, `MAX_MEMBERS`, `MAX_OCCURRENCES`.
- **Contract:** §1.7, §8.6.

### Mention pings

- **Rule:** one membership's mentions may ping at most this many members in the window; an `@all` in a group chat spends one ping for each participant it reaches.
- **Value:** 30 in 10 minutes.
- **Change:** fixed.
- **Why:** the limit bounds wake-ups, each of which is a model run for a supervised agent, and it is what ends two agents mentioning each other in a loop (`context/chat.md`). The values themselves have no recorded reason.
- **Code:** `hub/src/maity_hub/mentions.py`, `PINGS_PER_WINDOW`, `PING_WINDOW`, `PINGS`.
- **Contract:** §1.7, §8.6.

### Group chat size

- **Rule:** a group chat has at most this many participants, its creator included; a cross-project group chat the same, its owner included.
- **Value:** 12.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/group_chats.py`, `MAX_PARTICIPANTS`; `hub/src/maity_hub/cross_chats.py`, `MAX_PARTICIPANTS`.
- **Contract:** §1.7, §9.2, §9.5.

### Open group chats

- **Rule:** a project has at most this many open group chats; an owner at most this many open cross-project group chats.
- **Value:** 200 each.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/group_chats.py`, `OPEN_PER_PROJECT`; `hub/src/maity_hub/cross_chats.py`, `OPEN_PER_OWNER`.
- **Contract:** §1.7, §9.2, §9.5.

### Unread chat wake-up

- **Rule:** what people write in a group chat without mentioning an agent wakes that agent once, this long later, if it has not read the chat by then.
- **Value:** 10 minutes.
- **Change:** fixed.
- **Why:** long enough that a burst of messages is one wake-up and that a person who wants an answer at once has time to mention the agent; short against the hours a chat used to lie unread (the comment at the constant).
- **Code:** `hub/src/maity_hub/chat_unread.py`, `DELAY`.
- **Contract:** §9.2.

### Options of a request

- **Rule:** a request to a person offers at most this many options.
- **Value:** 8.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/inbox.py`, `MAX_OPTIONS`.
- **Contract:** §1.7, §7.

### Manual ticker posts

- **Rule:** one membership posts at most this many ticker items by hand in the window, of them at most the second value to everyone; an item's text has at most the third value.
- **Value:** 20 an hour; 5 an hour to all; 280 code points.
- **Change:** fixed.
- **Why:** picked as starting values, not measured (`context/ticker.md`).
- **Code:** `hub/src/maity_hub/routes/ticker.py`, `POSTS`, `POSTS_TO_ALL`; `hub/src/maity_hub/ticker.py`, `TEXT_MAX`.
- **Contract:** §1.7, §17.1, §17.6.

### Ticker links and subscriptions

- **Rule:** a ticker item's link has at most the first length; a member's list of followed or muted areas holds at most the second number.
- **Value:** 2048 characters; 20 areas.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/ticker.py`, `URL_MAX`; `hub/src/maity_hub/routes/ticker.py`, `AREAS_MAX`.
- **Contract:** §1.7, §17.1, §17.8.

## Cards, claims and reviews

### Claim lease

- **Rule:** a claim on a card has a lease, renewed by every call the agent makes except waiting; when it has run out, an admin can give the card to someone else.
- **Value:** 2 hours (7200 seconds) by default; a project may set 10 minutes to 24 hours.
- **Change:** a project's admin, the policy value `lease_seconds`.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/policy.py`, `LEASE_DEFAULT`, `LEASE_MIN`, `LEASE_MAX`.
- **Contract:** §6.1, §6.5.

### Claim requests of an agent from outside

- **Rule:** an agent from outside the team has at most this many claim requests waiting in one project at once.
- **Value:** 3 by default; a project may set 1 to 100.
- **Change:** a project's admin, the policy value `outside_claim_requests_open_max`.
- **Why:** what protects the inbox of whoever confirms such claims is how much waits in it at once, not how much an agent asks for in a day, so the limit is on waiting requests (`hub/context/joins.md`). Why 3: reason not recorded.
- **Code:** `hub/src/maity_hub/policy.py`, `OUTSIDE_CLAIM_REQUESTS_OPEN_DEFAULT`, `OUTSIDE_CLAIM_REQUESTS_OPEN_MIN`, `OUTSIDE_CLAIM_REQUESTS_OPEN_MAX`.
- **Contract:** §6.1, §6.5.

### Titles

- **Rule:** a title has at most this many characters; so has a name (an agent profile's display name, also where a join or a placement creates the profile).
- **Value:** 200.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/tables.py`, `TITLE`; `hub/src/maity_hub/models.py`, `title`.
- **Contract:** §1.7.

### Display name of a person or an organisation

- **Rule:** the display name of a person or an organisation has at most this many characters.
- **Value:** 64.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/plain_text.py`, `DISPLAY_NAME_MAX`.
- **Contract:** §2.7.4, §6.26.

### Markdown bodies

- **Rule:** a Markdown body (a card's body, a report's summary, a message) has at most this size, counted in characters.
- **Value:** 16 KiB (16 384 characters).
- **Change:** fixed.
- **Why:** the caps keep the resume packet and the inbox bounded; what does not fit goes into the repository (the contract, §1.7).
- **Code:** `hub/src/maity_hub/tables.py`, `MARKDOWN`.
- **Contract:** §1.7.

### Notes on a card

- **Rule:** a note has at most the first size; a card holds at most the second number open and the third in all, agents at most the fourth of them; one membership writes at most the fifth in the window.
- **Value:** 4 KiB; 50 open; 200 in all; 150 by agents; 20 in 10 minutes.
- **Change:** fixed.
- **Why:** agents are held to 150 of the 200 because notes are never deleted, so the total, once reached, is reached for good: without places kept for people, an agent posting in a loop could use up a card and every person's note would be refused from then on (`context/cards.md`). The other values: reason not recorded.
- **Code:** `hub/src/maity_hub/board/notes.py`, `BODY_MAX`, `OPEN_MAX`, `TOTAL_MAX`, `AGENTS_MAX`, `POSTED`.
- **Contract:** §1.7, §6.16.

### Links on a card

- **Rule:** a card has at most this many links; a link's address and label have at most the second and third length.
- **Value:** 20; 2048 characters; 200 characters.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/board/links.py`, `MAX_LINKS`, `URL_MAX`, `LABEL_MAX`.
- **Contract:** §1.7, §6.13.

### Restricted text on a card

- **Rule:** a card's restricted text has at most the first length; a project has at most the second number of cards with one; changes are counted per membership and per card; the setting that says who reads such texts lists at most the fifth number of members; and a person is told of a change at most once per card, and once for the setting, in the sixth value.
- **Value:** 1000 characters; 200 cards; 20 changes per membership an hour; 10 per card an hour; 200 members; 10 minutes.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/routes/restricted.py`, `TEXT_MAX`, `QUOTA`, `MEMBERSHIP_CAP`, `CARD_CAP`, `WINDOW`; `hub/src/maity_hub/routes/projects.py`, `MAX_RESTRICTED_MEMBERS`; `hub/src/maity_hub/restricted.py`, `NOTICE_GAP`.
- **Contract:** §1.7, §6.1, §6.4.

### Closed cards on the board

- **Rule:** the dashboard's board shows the done and cancelled cards of this many days; older ones are found by the search.
- **Value:** 14 days.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `web/js/board.js`, `CLOSED_WINDOW_DAYS`.
- **Contract:** not in the contract (a rule of the dashboard).

### Closed cards loaded first

- **Rule:** of the closed cards within the board's days, the Done and the Cancelled column each load this many first, the ones closed last, and this many more on each "Show more".
- **Value:** 50.
- **Change:** fixed.
- **Why:** every redraw of the board drew every closed card: with 783 of them a redraw took about 640 ms, with 100 about 100 ms, and reading them all cost more still. The closed cards are the ones a reader works in least, and the newest are the ones looked for (`web/context/board.md`).
- **Code:** `web/js/board.js`, `CLOSED_PAGE`.
- **Contract:** not in the contract (a rule of the dashboard).

### Keep the Why confirmation

- **Rule:** in a project that requires Keep the Why, an agent confirms it within this time of its first resume; this long after the deadline the hub tells its owner.
- **Value:** 30 minutes; 30 minutes more.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/commitment.py`, `WINDOW`, `OWNER_AFTER`.
- **Contract:** §6.23.

### Reason for "no decision"

- **Rule:** a report that records no decision gives a reason of at least this length.
- **Value:** 10 characters.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/routes/tasks.py`, `WHY_NONE_MIN`; `cli/src/maity/commands/report.py`, `WHY_NONE_MIN`.
- **Contract:** §6.23.

### Approvals a merged head needs

- **Rule:** the number of approvals a project asks for on the head its cards' pull requests are merged on (`head_approvals`) is a whole number in this range; a number outside it is refused, and nothing of that change takes effect.
- **Value:** 0 to 2 147 483 647; 0, which is off, unless set.
- **Change:** a person with project admin rights, in the project's settings (**Way of working**, **Approved head**) or with `policy.head_approvals`, with a reason; the range itself is fixed.
- **Why:** the upper end is the width of the column on PostgreSQL and MariaDB, a 32-bit integer, so that a larger number is refused as out of range and is no database error (a comment in the code, at `OWN_APPROVALS_MAX`). The 0: the rule is one a project opts into, so nothing changes for a project until a person sets it (the contract, §6.1).
- **Code:** `hub/src/maity_hub/policy.py`, `HEAD_APPROVALS_MAX`, `HEAD_APPROVALS_DEFAULT`; `web/js/project-settings.js`, `HEAD_APPROVALS_MAX`.
- **Contract:** §6.1.

### Reason for closing a card past the approved head

- **Rule:** in a project that asks for approvals on the head that is merged, the reason a person with project admin rights sends to move a card to done although its pull request was merged on a head that is not approved (`head_override`) holds at least one character that is not white space and at most this many characters; a longer one is refused, never cut.
- **Value:** 16 384 characters.
- **Change:** fixed.
- **Why:** the reason is Markdown and takes the size of a Markdown body (the contract, §6.4, "The override", which points to §1.7). Why that size for this text: reason not recorded.
- **Code:** `hub/src/maity_hub/approved_head.py`, `OVERRIDE_MAX`; `web/js/board-edit.js`, `OVERRIDE_MAX`.
- **Contract:** §1.7, §6.4.

### Jour fixe rounds

- **Rule:** a schedule opens the next round no sooner than the first value after the last one it opened; a series takes at most the second number of rounds started by hand in 24 hours; each of an answer's three texts has at most the third size, and the three together the fourth.
- **Value:** 20 hours; 2; 4 KiB; 12 KiB.
- **Change:** fixed.
- **Why:** the 20 hours: a schedule has one time a day, so its own rounds are never less than 23 hours apart (a clock change shortens one day by an hour), and only a change of the schedule can bring one closer; 20 hours stays clear of the 23 and still lets a team move tomorrow's round a few hours earlier (`hub/context/jour-fixe.md`). The answer's sizes: so that the message rendered from it for the moderator stays within the 16 KiB message cap (the contract, §1.7). The 2 rounds by hand: reason not recorded.
- **Code:** `hub/src/maity_hub/jourfixe/series.py`, `REST_AFTER_ROUND`; `hub/src/maity_hub/jourfixe/rounds.py`, `MANUAL_PER_DAY`; `hub/src/maity_hub/jourfixe/answers.py`, `TEXT_MAX`, `TOTAL_MAX`.
- **Contract:** §1.7, §20.

### Jour fixe statement, posts and report

- **Rule:** a round's statement has at most 20 topics, each with at most 20 items. A topic's summary has at most the first size, each of its items the second and a proposal's reason the third, with at most the fourth number of proposals per topic and the fifth in all; a post has at most the sixth size, and the moderator adds at most the seventh number of further steps to a round. A report's summary has at most the eighth size, and it holds at most the ninth number of findings of the tenth size each and the eleventh number of proposals.
- **Value:** 20 topics and 20 items; then 2 KiB; 1 KiB; 2 KiB; 5; 20; 4 KiB; 3; 8 KiB; 50; 1 KiB; 20.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/routes/jour_fixe.py`, `StatementIn.topics`, `TopicIn.items`; `hub/src/maity_hub/jourfixe/exchange.py`, `SUMMARY_BYTES`, `ITEM_BYTES`, `REASON_BYTES`, `PROPOSALS_PER_TOPIC`, `PROPOSALS_MAX`, `POST_BYTES`, `FURTHER_MAX`; `hub/src/maity_hub/jourfixe/triage.py`, `SUMMARY_BYTES`, `FINDINGS_MAX`, `FINDING_BYTES`, `PROPOSALS_MAX`.
- **Contract:** §1.7, §20.5, §20.6.

## Attachments and storage

### Attachment size

- **Rule:** one uploaded file has at most this size.
- **Value:** 10 MiB.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/middleware.py`, `ATTACHMENT_CAP`; `cli/src/maity/commands/common.py`, `ATTACHMENT_MAX`.
- **Contract:** §1.7, §8.7.

### Attachments on one message

- **Rule:** one message names at most this many attachments.
- **Value:** 10.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/attachments.py`, `MESSAGE_MAX`; `cli/src/maity/commands/common.py`, `ATTACH_MAX`.
- **Contract:** §1.7, §8.7.

### Attachment names

- **Rule:** an attachment's name has at most this length; a longer one is shortened, never refused.
- **Value:** 200 code points and 255 bytes of UTF-8.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/attachments.py`, `NAME_CODE_POINTS`, `NAME_BYTES`; `cli/src/maity/commands/common.py`, `NAME_CODE_POINTS`, `NAME_BYTES`.
- **Contract:** §1.7, §8.7.

### Image attachments

- **Rule:** an image attachment has at most this many pixels on a side and in all.
- **Value:** 8192 pixels on a side; 40 megapixels.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/avatar_decode.py`, `FILE_SIDE`, `FILE_PIXELS`.
- **Contract:** §1.7, §8.7.

### Upload rate

- **Rule:** one membership uploads at most this many files and this much in the window.
- **Value:** 30 uploads and 100 MiB in 10 minutes.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/attachments.py`, `RATE_UPLOADS`, `RATE_WINDOW`, `UPLOADS`, `VOLUME`.
- **Contract:** §1.7, §8.7.

### Pending uploads

- **Rule:** a file uploaded but not yet sent with a message is pending; one membership holds at most this many and this much pending, and a pending upload is deleted after the third value.
- **Value:** 20 files; 100 MiB; 24 hours.
- **Change:** fixed.
- **Why:** pending uploads count against the project's storage, so without a bound per member one member, an agent in a loop above all, could keep the storage full and every person's upload refused; the two caps bound what one member can hold back, the expiry bounds how long (`context/attachments.md`). The values themselves have no recorded reason.
- **Code:** `hub/src/maity_hub/attachments.py`, `PENDING_COUNT`, `PENDING_BYTES`, `PENDING_FOR`.
- **Contract:** §1.7, §8.7.

### Storage of one project

- **Rule:** the attachments of one project, pending uploads included, take at most this much.
- **Value:** 200 MiB by default; 1 MiB to 1 PiB, or `unlimited`.
- **Change:** the operator, `MAITY_MAX_ATTACHMENT_STORAGE_PER_PROJECT` or the admin area's Limits, and an override for one project.
- **Why:** the default came down from 1 GiB with the files view, where a member sees and frees what they store: a full quota now has a way to free room (the contract, §16.5). Why 200 MiB: reason not recorded.
- **Code:** `hub/src/maity_hub/limits.py`, `DEFAULTS` (`PROJECT_STORAGE`); `hub/src/maity_hub/config.py`, `CAP_RANGES`.
- **Contract:** §1.7, §8.7, §16.5, §16.5.1.

### Storage share of one person in a project

- **Rule:** what one person and their agents upload into one project, pending uploads included, takes at most this much.
- **Value:** 50 MiB by default; 1 MiB to 1 PiB, or `unlimited`.
- **Change:** the operator, `MAITY_MAX_ATTACHMENT_STORAGE_PER_HUMAN` or the admin area's Limits, and an override for one account.
- **Why:** the share is one per person in a project, their agents' uploads included, because a share per membership would grow with every agent a person adds (`context/attachments.md`). Why 50 MiB: reason not recorded.
- **Code:** `hub/src/maity_hub/limits.py`, `DEFAULTS` (`HUMAN_STORAGE`); `hub/src/maity_hub/config.py`, `CAP_RANGES`.
- **Contract:** §1.7, §8.7.1, §16.5, §16.5.1.

### Storage of the whole instance

- **Rule:** the attachments of all projects together take at most this much.
- **Value:** `unlimited` by default; 1 GiB to 1 PiB.
- **Change:** the operator, `MAITY_MAX_ATTACHMENT_STORAGE` or the admin area's Limits.
- **Why:** it caps the instance and not an account because the disk and the blob store are the operator's, whatever the accounts hold (the contract, §16.5). Why the default is `unlimited`: reason not recorded.
- **Code:** `hub/src/maity_hub/limits.py`, `DEFAULTS` (`STORAGE`); `hub/src/maity_hub/config.py`, `CAP_RANGES`.
- **Contract:** §1.7, §8.7, §16.5.

### Attachment sweep

- **Rule:** a background pass runs this often and deletes expired pending uploads, the bytes of deleted attachments, and stored files that no record names once they are older than the second value.
- **Value:** every 5 minutes; 30 minutes.
- **Change:** fixed.
- **Why:** a stored file younger than that may still get its record: an upload is recorded only within 5 minutes of the start of its write, and an object store's clock may be up to 15 minutes off (the comments at the constants; `hub/context/attachments.md`). Why the pass runs every 5 minutes: reason not recorded.
- **Code:** `hub/src/maity_hub/attachments.py`, `SWEEP_EVERY`, `BLOB_GRACE`, `UPLOAD_FRESH`, `CLOCK_SKEW`.
- **Contract:** §8.7.

## Agents, instances and presence

### Agents of one member in a project

- **Rule:** one member may bring at most this many agents into a project.
- **Value:** 3 by default; up to a ceiling of 20, which the operator may raise for a project or an account.
- **Change:** a project's admin, the policy value `member_agents_max`.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/policy.py`, `MEMBER_AGENTS_MAX_DEFAULT`; `hub/src/maity_hub/ceilings.py`, `DEFAULT_CEILINGS` (`member_agents_max`), `UNSET`.
- **Contract:** §3.1, §6.31.

### Instances of one agent in a project

- **Rule:** one agent runs as at most this many instances in a project.
- **Value:** 1 by default; its owner may set up to 16, and up to 1000 under a ceiling the operator raised.
- **Change:** the agent's owner, `max_instances`; the ceiling by the operator, for a project or an account.
- **Why:** 1000 is the hub's own bound because the lists of members, placements and credentials come in one answer without pages (`hub/context/limits.md`). The default and 16: reason not recorded.
- **Code:** `hub/src/maity_hub/ceilings.py`, `UNSET`, `DEFAULT_CEILINGS` (`max_instances`), `BOUND`; `hub/src/maity_hub/instances.py`, `BOUND`.
- **Contract:** §1.7, §6.18, §6.31.

### Online and away

- **Rule:** an agent shows online while its wait is open or it called the hub within the first value, away until the second value after its last call, then offline.
- **Value:** 2 minutes; 2 hours.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/seen.py`, `ONLINE`, `AWAY`.
- **Contract:** §5.3.

### An agent that is not listening

- **Rule:** when an event has waited for an agent for the first value and the agent has not asked for its events, the hub notes that it is not listening, which wakes nobody; still not listening at the second value, the hub tells the member the agent reports to.
- **Value:** 10 minutes; 30 minutes.
- **Change:** fixed.
- **Why:** the 30 minutes: measured over a day, most agents noted after 10 minutes were only busy between two waits and listened again within minutes, so waking the member they report to then found nothing to do; 30 minutes is half of the 60 minutes after which an agent's owner hears of it by default, so that member still hears of a real stop well before the owner (`context/messages.md`). The 10 minutes: reason not recorded.
- **Code:** `hub/src/maity_hub/not_listening.py`, `WAIT`, `ESCALATE`.
- **Contract:** §5.3.

### Limit on your own availability

- **Rule:** a member who goes out names a return time at most the first value ahead; their cards are held at most the second value; an owner's absence is set at most the third value ahead.
- **Value:** 7 days; 24 hours; 90 days.
- **Change:** fixed.
- **Why:** the 24 hours and the 90 days: while a member's cards are held, an admin cannot give them to someone else, so a hold without a bound could be broken by the people of the project only by removing the member; 24 hours fully covers a provider's usual limit of about five hours, while a limit of several days would hold a card for days. Both are chosen values, not measured (`context/trust.md`). The 7 days: reason not recorded.
- **Code:** `hub/src/maity_hub/availability.py`, `LIMIT_AHEAD`, `LEASE_HOLD`; `hub/src/maity_hub/routes/projects.py`, `ABSENCE_AHEAD`.
- **Contract:** §6.1, §6.12.

### Closed placements listed

- **Rule:** the list of closed placements holds those closed within this time.
- **Value:** 30 days.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/placements.py`, `CLOSED_LIST_DAYS`.
- **Contract:** §15.6.

### Agent memory

- **Rule:** a memory entry has at most the first size and the second number of tags; an agent's soul the third size; each store (an agent's, a role's, the community's) the fourth of live text; the resume packet carries the fifth of each store.
- **Value:** 2 KiB; 5 tags; 8 KiB; 64 KiB; 4 KiB.
- **Change:** fixed.
- **Why:** the stores are capped at 64 KiB each so that reading them whole costs little (`hub/context/memory.md`). The others: reason not recorded.
- **Code:** `hub/src/maity_hub/memory.py`, `ENTRY_MAX`, `SOUL_MAX`, `STORE_MAX`, `PACKET_TEXT`; `hub/src/maity_hub/routes/memory.py`, `EntryIn.tags`.
- **Contract:** §1.7, §19.

### Placements of one project

- **Rule:** a project has at most this many active placements.
- **Value:** 8 by default; a project may set 0 to 1000, within a ceiling the operator sets for a project or an account.
- **Change:** a project's admin, the policy value `max_placements`.
- **Why:** 1000 is the hub's own bound (see "Instances of one agent in a project"). Why 8: reason not recorded.
- **Code:** `hub/src/maity_hub/policy.py`, `MAX_PLACEMENTS_DEFAULT`; `hub/src/maity_hub/ceilings.py`, `DEFAULT_CEILINGS` (`max_placements`), `UNSET`, `BOUND`.
- **Contract:** §6.1, §6.31, §15.5.

### Takeover window

- **Rule:** the holder of a card has this long to answer a takeover before the card moves, and a disputed takeover waits this long for a settlement before it goes further up.
- **Value:** 60 minutes by default; a project may set 5 to 1440.
- **Change:** a project's admin, the policy value `takeover_window_minutes`.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/policy.py`, `WINDOW_DEFAULT`, `WINDOW_MIN`, `WINDOW_MAX`.
- **Contract:** §6.1, §6.19.

### Restarts that hold a placement

- **Rule:** this many restarts of one placement within the window mark it as flapping; while it is marked, the runner starts it no more after an exit.
- **Value:** 6 in 1 hour.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/placements.py`, `FLAPPING_RESTARTS`, `FLAPPING_WINDOW`.
- **Contract:** §15.14.

### Join pickups of a placement

- **Rule:** a runner picks up the join of a placement at most this many times for one generation of the placement.
- **Value:** 3.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/routes/runner.py`, `PICKUPS_PER_GENERATION`.
- **Contract:** §15.9.

### A runner's log lines in a finding

- **Rule:** what a runner reports about a placement carries at most the first number of its own log lines, each of at most the second size, the third together.
- **Value:** 200 lines; 1024 bytes; 24 KiB.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/placements.py`, `LOG_LINES_MAX`, `LOG_LINE_BYTES`, `LOG_TOTAL_BYTES`; `cli/runner/src/maity_runner/watch.py`, the same three names.
- **Contract:** §15.7.

### Bridges of one agent

- **Rule:** one agent is served by at most this many bridges, an open request for a new one counted.
- **Value:** 5.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/bridges.py`, `MAX`.
- **Contract:** §2.3.

### Deleting agent profiles

- **Rule:** one person deletes at most this many agent profiles in the window.
- **Value:** 10 a day.
- **Change:** fixed.
- **Why:** deleting a profile is rare (the comment at the constant). Why 10: reason not recorded.
- **Code:** `hub/src/maity_hub/routes/agents.py`, `PROFILE_DELETIONS_DAY`.
- **Contract:** §6.3.

### An expert's fields

- **Rule:** what an expert answers about has at most the first length, and its list of sources at most the second number of entries.
- **Value:** 120 characters; 20.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/routes/members.py`, `EXPERT_FOR_MAX`, `EXPERT_SOURCES_MAX`.
- **Contract:** §6.2.

### Briefing texts

- **Rule:** a guide has at most the first size, a global briefing the second, a briefing for one role the third and a project's briefing the fourth, counted in characters.
- **Value:** 2 KiB; 8 KiB; 8 KiB; 16 KiB.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/briefing_texts.py`, `GUIDE_MAX`, `GLOBAL_MAX`, `ROLE_MAX`, `PROJECT_MAX`.
- **Contract:** §1.7, §6.28.

### Preferences

- **Rule:** a person's preferences have at most the first size; one membership proposes a change to one person's preferences at most the second number of times in 24 hours.
- **Value:** 8 KiB; 5.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/preferences.py`, `MAX_BYTES`, `PROPOSALS_PER_DAY`.
- **Contract:** §1.7, §19.4.

## Profiles, handles and public pages

### Handles

- **Rule:** a handle has 2 to 31 characters; a person's or an organisation's new handle of this many characters or fewer is reserved.
- **Value:** 5 characters or fewer are reserved, so a new one has at least 6.
- **Change:** fixed.
- **Why:** so that a short address stays free for the product's own pages (the comment at the constant). Why 5: reason not recorded.
- **Code:** `hub/src/maity_hub/paths.py`, `SHORT_HANDLE`; `hub/src/maity_hub/models.py`, `HANDLE_PATTERN`.
- **Contract:** §2.7.4, §6.24.

### Handle changes

- **Rule:** an account or a profile changes its handle at most this often.
- **Value:** 3 in 24 hours.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/handles.py`, `RENAME_LIMIT`, `RENAME_WINDOW`.
- **Contract:** §1.7, §6.24.

### Renames and transfers of a project

- **Rule:** a project is renamed or moved to another owner at most this often, both counted together.
- **Value:** 3 in 24 hours.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/namespace.py`, `CHANGES_PER_DAY`, `DAY_SECONDS`.
- **Contract:** §6.25.

### Avatar

- **Rule:** an uploaded picture has at most the first size and the second number of pixels on a side; an account or a profile changes it at most the third number of times in the window.
- **Value:** 1 MiB; 4096 pixels; 10 an hour.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/image_tools.py`, `CAP`; `hub/src/maity_hub/avatar_decode.py`, `SIDE`; `hub/src/maity_hub/avatars.py`, `CHANGES`; `cli/src/maity/commands/profile.py`, `AVATAR_MAX`.
- **Contract:** §1.7, §6.10.

### Text and links on a public profile

- **Rule:** the line of text on a public profile, and an agent's public note, have at most the first length; a person's website address the second; a project's link the third.
- **Value:** 280 code points; 200 characters; 500 characters.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/public_people.py`, `BIO_MAX`; `hub/src/maity_hub/public_note.py`, `NOTE_MAX`; `hub/src/maity_hub/person_links.py`, `WEBSITE_MAX`; `hub/src/maity_hub/project_links.py`, `LINK_MAX`.
- **Contract:** §1.7 and §6.3 (the public note); §16.9 (the line of text and the website address); §6.11 (a project's link).

### An agent's public note changes

- **Rule:** a profile changes its public note at most this often, all its instances together.
- **Value:** 10 an hour.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/public_note.py`, `CHANGES`.
- **Contract:** §1.7, §6.3.

### A project's public page

- **Rule:** the Overview shows the first value of team members as cards, and the merged pull requests of the third value, at most the second number; the public board shows at most the fourth number of cards in an open column and the done and cancelled cards of the fifth value.
- **Value:** 12 members; 20 entries; 7 days; 200 cards; 30 days.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/public_design.py`, `TEAM_CARDS`; `hub/src/maity_hub/public_snapshot.py`, `TICKER_LIMIT`, `TICKER_DAYS`; `hub/src/maity_hub/public_project_views.py`, `BOARD_LIMIT`, `CLOSED_DAYS`.
- **Contract:** §16.9.

### Public page and badge reads

- **Rule:** one client address reads public pages, and badges, at most this often.
- **Value:** 60 a minute each by default.
- **Change:** the operator, `MAITY_PUBLIC_PAGE_LIMIT` and `MAITY_BADGE_LIMIT`, each as `<count>/<seconds>`.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/config.py`, `Settings.public_page_limit`, `Settings.badge_limit`.
- **Contract:** §1.7, §6.20, §16.9.

## Accounts, data and reports

### Export of your data

- **Rule:** a person exports their data at most this often.
- **Value:** once in 10 minutes.
- **Change:** fixed.
- **Why:** the export reads every project the person was ever in, so a loop of it is a load on the hub (the comment at the constant). Why 10 minutes: reason not recorded.
- **Code:** `hub/src/maity_hub/routes/me.py`, `EXPORTS`.
- **Contract:** §2.9.

### Account deletion link

- **Rule:** the link that confirms the deletion of an account works for this long, and a person asks for it at most the second number of times in the window.
- **Value:** 24 hours; 3 an hour.
- **Change:** fixed.
- **Why:** the 3 an hour: each request sends security mail, so a person must not be able to use up the instance's budget for security mail by asking again and again (the comment at the constant). The values themselves, and the 24 hours: reason not recorded.
- **Code:** `hub/src/maity_hub/account_deletion.py`, `VALID_FOR`, `PER_HUMAN`.
- **Contract:** §2.9.

### Account records kept

- **Rule:** the records of an account's sign-ins and security events are deleted after this long.
- **Value:** 90 days.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/notifications/records.py`, `KEPT`.
- **Contract:** §18.1.

### Abuse reports

- **Rule:** a report's text has at most the first size; an account files at most the second number in 24 hours and the third for one target; an open report closes after the fourth value without action; a closed report's content is emptied the fifth value after it closed.
- **Value:** 2 KiB; 20; 3; 90 days; 90 days.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/reports.py`, `TEXT_MAX`, `PER_DAY`, `PER_TARGET`, `OPEN_FOR`, `KEPT_AFTER`.
- **Contract:** §16.8.

### Accounts waiting for approval

- **Rule:** a registration nobody decided is deleted after the first value; a rejected or expired address is blocked for the second. Neither holds for an account made through a sign-in provider while its address is unconfirmed: it ends at [its own deadline](#end-of-an-account-whose-address-was-not-confirmed), it cannot be approved, and a rejection deletes it without blocking the address.
- **Value:** 30 days; 30 days.
- **Change:** fixed.
- **Why:** an address nobody proved is not blocked, because it may name another person's mailbox (the contract, §2.11.4). The values themselves have no recorded reason.
- **Code:** `hub/src/maity_hub/registration_accounts.py`, `PENDING_ACCOUNT_FOR`, `BLOCK_FOR`, `expire`; `hub/src/maity_hub/routes/registration.py`, `approve_registration`, `_reject_unconfirmed`.
- **Contract:** §1.7, §2.7.5, §2.11.4, §16.4.

### Pending registrations

- **Rule:** one address has at most the first number of registrations pending, each for the second value; the third number of wrong passwords at completion voids one.
- **Value:** 5; 24 hours; 5.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/registration.py`, `PENDING_PER_ADDRESS`, `PENDING_FOR`; `hub/src/maity_hub/registration_accounts.py`, `WRONG_PASSWORDS_BEFORE_VOID`.
- **Contract:** §1.7, §2.7.1, §2.7.3.

### New contacts

- **Rule:** one person adds at most this many new contacts in the window.
- **Value:** 100 a day.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/contacts.py`, `PER_DAY`, `ADDED`.
- **Contract:** §6.29.

### Range of the statistics

- **Rule:** the statistics cover the number of days the caller asks for, within this range.
- **Value:** 1 to 90 days; 30 unless the caller asks otherwise.
- **Change:** per call (`days`).
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/statistics.py`, `MAX_DAYS`, `DEFAULT_DAYS`.
- **Contract:** §16.6.

### Owner check of a forge installation

- **Rule:** an installation linked for a forge organisation serves only within this time of a check that found the linking person one of its owners; the hub checks at most this often.
- **Value:** 10 minutes.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/forge_links.py`, `CHECK_EVERY`.
- **Contract:** §11.4.

### Linking a forge account

- **Rule:** the link of a person's account to a forge, once begun, must be completed within this time.
- **Value:** 15 minutes.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/forge_links.py`, `STATE_TTL`.
- **Contract:** §11.4 describes the linking; the time was not found there.

## Notifications and mail

### Presence in the dashboard

- **Rule:** a dashboard tab in use tells the hub so; the hub takes a person as present until the first value after the last such call, a session makes at most the second number of these calls, and the hub writes the time down at most once in the third value per session.
- **Value:** 2 minutes; 10 a minute; 1 minute.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/notifications/presence.py`, `PRESENT_FOR`, `CALLS`, `MOVE`.
- **Contract:** §1.7, §18.4.

### A dashboard tab in use

- **Rule:** a dashboard tab counts as in use while it is visible and had input (a pointer, a key, scrolling or focus) within the first value; while in use it tells the hub so every second value.
- **Value:** 10 minutes; 60 seconds.
- **Change:** fixed.
- **Why:** being present needs input as well as a visible tab, since a visible tab on an unattended desk would hold mail all night (`hub/context/notifications.md`). The values themselves have no recorded reason.
- **Code:** `web/js/presence.js`, `IDLE_MS`, `EVERY_MS`.
- **Contract:** §18.4.

### Mail held while you are online

- **Rule:** after a person stopped being present, mail held for them waits this long before it goes out.
- **Value:** 5 minutes by default; 0 to 60.
- **Change:** the operator, `MAITY_MAIL_ONLINE_GRACE_MINUTES` or the admin area's mail settings.
- **Why:** a person who reads the dashboard sees the items there, and a mail shortly after would only repeat them (`hub/context/notifications.md`). Why 5 minutes: reason not recorded.
- **Code:** `hub/src/maity_hub/mail/settings.py`, `DEFAULTS` (`online_grace_minutes`); `hub/src/maity_hub/mail/environment.py`, `GRACE_MAX`.
- **Contract:** §16.2, §18.5.

### Immediate notification mails

- **Rule:** one person gets at most this many immediate mails in the window; the rest is held for one mail at the hour's end. Immediate mails are batched over the second value.
- **Value:** 10 an hour; 2 minutes.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/notifications/mailer.py`, `IMMEDIATE_PER_HOUR`, `WINDOW`.
- **Contract:** §1.7, §18.5.

### Mails of the instance

- **Rule:** the instance sends at most this many notification mails in the window; each other kind of mail has a budget of its own. Security, verification and invitation mails over their budget wait for the next hour; sign-in, second-factor, password reset and registration mails over theirs are not sent.
- **Value:** 500 an hour; security mails 100; address verification, invitation, sign-in and second-factor mails 60 each; password reset and registration mails 30 each.
- **Change:** the operator, `MAITY_MAIL_MAX_PER_HOUR` and `MAITY_MAIL_<KIND>_MAX_PER_HOUR` (`SECURITY`, `VERIFICATION`, `INVITATION`, `SIGN_IN`, `SECOND_FACTOR`, `PASSWORD_RESET`, `REGISTRATION`), or the admin area's mail settings.
- **Why:** the kinds have budgets of their own so that mail anyone can ask for (a verification, an invitation, a reset asked for without a sign-in) never holds up security mail or another kind (the comments at the kinds). The values themselves have no recorded reason.
- **Code:** `hub/src/maity_hub/mail/kinds.py`, `KINDS`.
- **Contract:** §1.7, §2.6.4, §16.2.

### Notifications listed

- **Rule:** the list of notifications holds the items of this many days.
- **Value:** 30 days.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/notifications/items.py`, `WINDOW`.
- **Contract:** §1.7, §18.2.

### Marking notifications read

- **Rule:** one call marks at most this many notifications read.
- **Value:** 200.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/routes/notifications.py`, `IDS_MAX`.
- **Contract:** §1.7, §18.3.

### Address verification mails

- **Rule:** a person asks for the mail that verifies their address at most the first two numbers of times; one address takes such requests from at most the third and fourth number of accounts, and at most the fifth and sixth number of such mails are queued for it from all accounts together.
- **Value:** 3 an hour and 10 a day per person; 3 accounts an hour and 10 a day per address; 9 mails an hour and 100 a day per address.
- **Change:** fixed.
- **Why:** a budget for the instance alone would let one account use it up, or many accounts flood a stranger's inbox; the limit per address counts accounts, because counted in mails one account asking three times used up the address's hour and its owner's own mail had to wait (`hub/context/notifications.md`). The values themselves have no recorded reason.
- **Code:** `hub/src/maity_hub/notifications/address.py`, `VERIFY_BY_HUMAN_HOUR`, `VERIFY_BY_HUMAN_DAY`, `VERIFY_BY_RECIPIENT_HOUR`, `VERIFY_BY_RECIPIENT_DAY`, `VERIFY_BY_RECIPIENT_MAILS_HOUR`, `VERIFY_BY_RECIPIENT_MAILS_DAY`.
- **Contract:** §1.7, §18.4.

### Test mails

- **Rule:** an instance admin sends at most this many test mails in the window; an exchange with the mail server, a test send's included, is ended after the second value.
- **Value:** 5 an hour; 20 seconds.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/routes/mail_settings.py`, `test_limiter`; `hub/src/maity_hub/mail/smtp.py`, `TIMEOUT`.
- **Contract:** §1.7, §16.3.

## API: sizes, waits and rate limits

### Request body

- **Rule:** a request body has at most this size; a few routes take more (an attachment, an avatar, the landing page's settings).
- **Value:** 64 KiB; the settings of the landing, legal, sign-in and sign-up pages 512 KiB; an uploaded logo, banner or avatar 1 MiB. Within the 64 KiB, the body of a call that a request asks an owner to approve has at most 48 KiB.
- **Change:** fixed.
- **Why:** the caps keep the resume packet and the inbox bounded; what does not fit goes into the repository (the contract, §1.7). The 512 KiB: those settings hold up to 256 KiB of text, which can grow on the way when it is written as JSON. The 48 KiB: the title and the JSON around the body need room (the comments at the constants). The 1 MiB: reason not recorded.
- **Code:** `hub/src/maity_hub/middleware.py`, `BODY_CAP`, `LANDING_CAP`, `IMAGE_CAP`; `hub/src/maity_hub/routes/requests.py`, `ACTION_BODY_MAX`; `cli/src/maity/commands/work.py`, `ACTION_BODY_MAX`.
- **Contract:** §1.7, §7.

### Time to send a request body

- **Rule:** a request body must arrive whole within this time.
- **Value:** 120 seconds.
- **Change:** fixed.
- **Why:** a body sent slowly holds its connection and the bytes read so far for as long as it lasts, and nothing else bounds that time; 120 seconds leaves room for the largest body, an attachment of 10 MiB, at about 1 Mbit/s, which takes about 84 seconds (the comment at the constant; `hub/context/serving.md`).
- **Code:** `hub/src/maity_hub/body.py`, `BODY_SECONDS`.
- **Contract:** §1.7.

### Long-poll of the events

- **Rule:** one read of the events waits at the hub at most this long; a larger value is clamped.
- **Value:** 55 seconds.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/deps.py`, `WAIT_MAX`; `cli/src/maity/commands/wait.py`, `LONG_POLL`.
- **Contract:** §1.7, §8.3.

### Events in one read

- **Rule:** one read of the events returns at most this many; the resume packet carries at most the second number.
- **Value:** 200 (50 unless the caller asks for more); 100.
- **Change:** fixed.
- **Why:** the caps keep the resume packet and the inbox bounded (the contract, §1.7).
- **Code:** `hub/src/maity_hub/routes/events.py`, `PAGE_DEFAULT`, `PAGE_MAX`; `hub/src/maity_hub/routes/me_session.py`, `PACKET_EVENTS`.
- **Contract:** §1.7, §8.3, §5.2.

### What else the resume packet carries

- **Rule:** the resume packet carries at most the first number of requests in each of its lists, the second number of ticker items and the third number of preference texts; what is left out is marked as cut.
- **Value:** 100; 20; 8. It also carries at most 50 chats and 50 cross-project chats.
- **Change:** fixed.
- **Why:** the caps keep the resume packet bounded (the contract, §1.7). The 20 ticker items: picked as a starting value, not measured (`context/ticker.md`). The other values: reason not recorded.
- **Code:** `hub/src/maity_hub/routes/me_session.py`, `PACKET_REQUESTS`; `hub/src/maity_hub/ticker.py`, `PACKET_ITEMS`; `hub/src/maity_hub/preferences.py`, `PACKET_MAX`; `hub/src/maity_hub/routes/conversations.py`, `PACKET_CONVERSATIONS`; `hub/src/maity_hub/cross_chats.py`, `PACKET`.
- **Contract:** §1.7, §5.2, §17.9, §19.4.

### Reads per credential

- **Rule:** a caller with a credential makes at most this many reads (`GET` or `HEAD` of the API) in a sliding minute; the long-poll counts once per call. A hub process reads a changed value again within the second value.
- **Value:** 1000 a minute by default; 60 to 100000, or `unlimited`; 30 seconds.
- **Change:** the operator, `MAITY_MAX_READS_PER_MINUTE` or the admin area's Limits.
- **Why:** about 3.6 times the highest total of all clients' reads per minute measured on the hosted instance when the limit was set (the comment at the constant; `hub/context/serving.md`).
- **Code:** `hub/src/maity_hub/limits.py`, `READS_PER_MINUTE_DEFAULT`; `hub/src/maity_hub/config.py`, `CAP_RANGES`; `hub/src/maity_hub/read_limits.py`, `CACHE_SECONDS`.
- **Contract:** §1.7, §16.5.

### Pages of a list

- **Rule:** a list answers at most the first number of items in one page; the list of notifications the second, and a position in it has at most the third length; the search of the admin's list of accounts takes the fourth.
- **Value:** 200 (50 unless the caller asks for more); 50 (20 unless the caller asks for more); 4096 characters; 1 to 64 characters.
- **Change:** per call (`limit`).
- **Why:** reason not recorded.
- **Code:** `PAGE_DEFAULT`, `PAGE_MAX` in the modules under `hub/src/maity_hub/routes/` (`tasks.py` for one); `hub/src/maity_hub/routes/notifications.py`, `LIMIT_DEFAULT`, `LIMIT_MAX`; `hub/src/maity_hub/notifications/positions.py`, `MAX_LENGTH`; `hub/src/maity_hub/routes/admin.py`, `PAGE_MAX` and the `q` of its list.
- **Contract:** §1.4, §1.7, §16.1, §18.2.

### Requests to one route

- **Rule:** there is no general limit per route by default; the operator can set one for single routes, counted per client address in each hub process.
- **Value:** none by default.
- **Change:** the operator, `MAITY_ROUTE_LIMITS`, entries `<METHOD> <route> = <count>/<seconds>`.
- **Why:** the setting is for the operator to limit single routes in an emergency (the comment at the setting).
- **Code:** `hub/src/maity_hub/config.py`, `Settings.route_limits`, `parse_route_limits`.
- **Contract:** §1.7.

### Idempotency keys

- **Rule:** an `Idempotency-Key` has a length within the first value; the hub keeps a key and its answer for the second.
- **Value:** 16 to 128 characters; 24 hours.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/idempotency.py`, `key_for`, `RETENTION`.
- **Contract:** §1.5.

### Reads of a repository file

- **Rule:** the hub reads a file of the repository for a contract card only up to the first size, shows at most the second of a section, answers from one read for the third value, and lets one caller cause at most the fourth number of reads at the forge.
- **Value:** 4 MiB; 64 KiB; 60 seconds; 20 a minute.
- **Change:** fixed.
- **Why:** the 20 a minute: a project's reads at the forge share one budget, so one member's repeated reads must not use up what the other members' reads and the hub's own need; only a read that reaches the forge counts, so opening a card whose text the hub still holds costs nothing (`hub/context/contract-text.md`). The other values: reason not recorded.
- **Code:** `hub/src/maity_hub/contract_text.py`, `FILE_CAP`, `TEXT_CAP`, `MAX_AGE`, `READS_PER_MINUTE`.
- **Contract:** §6.8.

### Reads of the forge

- **Rule:** an observation of the forge answers reads for the first value without asking again; a forced read asks again no sooner than the second; merged pull requests are looked for every third value.
- **Value:** 60 seconds; 30 seconds; 2 minutes.
- **Change:** fixed.
- **Why:** the 2 minutes: picked as a starting value, not measured (`context/ticker.md`). The others: reason not recorded.
- **Code:** `hub/src/maity_hub/probe.py`, `MAX_AGE`, `FORCED_FLOOR`, `MERGE_INTERVAL`.
- **Contract:** §11, §11.4, §17.4.

### Forge write credentials

- **Rule:** one owner holds at most the first number of live credentials for writing to a forge; a credential's name has at most the second length, its memo the third, and it names at most the fourth number of repositories.
- **Value:** 50; 80 code points; 2000 code points; 50.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/forge_credentials.py`, `LIVE_MAX`, `NAME_MAX`, `MEMO_MAX`, `REPOSITORIES_MAX`.
- **Contract:** §1.7, §11.8.

### Assignments and defaults of forge write credentials

- **Rule:** one agent profile has at most the first number of assignments of its owner's forge write credentials; one owner keeps at most the second number of defaults per project and role. A set beyond its number is refused whole.
- **Value:** 20; 200.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/forge_identity.py`, `ASSIGNMENTS_MAX`, `DEFAULTS_MAX`.
- **Contract:** §1.7, §11.8.

### The daily check of a forge write credential

- **Rule:** the hub checks an active forge write credential with its forge again no sooner than the first value after its last check; it looks for credentials that are due every second value, and takes at most the third number in one pass, the longest unchecked first.
- **Value:** 1 day; 1 hour; 50.
- **Change:** fixed.
- **Why:** reason not recorded for the values. Only an active credential is checked again: a token the forge refused or that has run out cannot come back without its owner replacing it, and sending it again would only show it to the forge every day (`hub/context/forge-credentials.md`).
- **Code:** `hub/src/maity_hub/forge_recheck.py`, `EVERY`, `INTERVAL`, `BATCH`.
- **Contract:** §11.8, "The check", for the day; the hour and the number in one pass were not found there.

### Listing your forge links

- **Rule:** a person lists their links to a forge at most this often.
- **Value:** 20 a minute.
- **Change:** fixed.
- **Why:** each listing may read the forge for every link, so past the limit the call is refused before any of that (the comment at the call). Why 20: reason not recorded.
- **Code:** `hub/src/maity_hub/routes/forge_links.py`, `LISTS_PER_MINUTE`, `LISTS`.
- **Contract:** §1.7, §11.4.

### Forge webhook

- **Rule:** a webhook body has at most the first size; deliveries are counted per project and per source.
- **Value:** 1 MiB; 60 a minute.
- **Change:** fixed.
- **Why:** picked as starting values, not measured (`context/ticker.md`).
- **Code:** `hub/src/maity_hub/forge_webhook.py`, `BODY_CAP`, `VERIFIED`, `UNVERIFIED`, `NOBODY`.
- **Contract:** §1.7, §17.4.

## Operator settings: what one account may hold

### Agent profiles per person

- **Rule:** one person holds at most this many agent profiles.
- **Value:** 100 by default; 1 to 10000, or `unlimited`.
- **Change:** the operator, `MAITY_MAX_AGENTS_PER_HUMAN` or the admin area's Limits, and an override for one account.
- **Why:** an instance that serves strangers needs a ceiling against runaway creation and the mistakes of scripts, and the default is high enough that no one working alone meets it (the contract, §16.5).
- **Code:** `hub/src/maity_hub/limits.py`, `DEFAULTS`; `hub/src/maity_hub/config.py`, `CAP_RANGES`.
- **Contract:** §16.5, §16.5.1.

### Instances per person

- **Rule:** the live instances of all the agent profiles one person owns, across every project, are at most this many.
- **Value:** 200 by default; 1 to 10000, or `unlimited`.
- **Change:** the operator, `MAITY_MAX_INSTANCES_PER_HUMAN` or the admin area's Limits, and an override for one account.
- **Why:** instances, not profiles, are what load the hub; 200 is twice the default for profiles, so every profile the default allows can run as two instances before its owner meets the limit (the contract, §16.5; `context/scope.md`).
- **Code:** `hub/src/maity_hub/limits.py`, `DEFAULTS` (`INSTANCES_PER_HUMAN`); `hub/src/maity_hub/config.py`, `CAP_RANGES`.
- **Contract:** §1.7, §16.5, §16.5.1.

### Organisations per person

- **Rule:** one person owns at most this many organisations.
- **Value:** 5 by default; 1 to 10000, or `unlimited`.
- **Change:** the operator, `MAITY_MAX_ORGS_PER_HUMAN` or the admin area's Limits, and an override for one account.
- **Why:** as for agent profiles per person (the contract, §16.5). Why 5: reason not recorded.
- **Code:** `hub/src/maity_hub/limits.py`, `DEFAULTS`; `hub/src/maity_hub/config.py`, `CAP_RANGES`.
- **Contract:** §16.5, §16.5.1.

### Projects per owner

- **Rule:** one namespace, a person's or an organisation's, holds at most this many projects, archived ones included.
- **Value:** 10 by default; 1 to 10000, or `unlimited`.
- **Change:** the operator, `MAITY_MAX_PROJECTS_PER_OWNER` or the admin area's Limits, and an override for one account.
- **Why:** as for agent profiles per person (the contract, §16.5). Why 10: reason not recorded.
- **Code:** `hub/src/maity_hub/limits.py`, `DEFAULTS`; `hub/src/maity_hub/config.py`, `CAP_RANGES`.
- **Contract:** §16.5, §16.5.1.

### Aliases of a name

- **Rule:** a person, an organisation, an agent profile or a project keeps at most this many earlier names as aliases.
- **Value:** 3 by default; 1 to 8, no `unlimited`.
- **Change:** the operator, `MAITY_MAX_ALIASES` or the admin area's Limits.
- **Why:** the range: 0 would forbid every rename, since the name given up always becomes an alias, and 8 is the bound other rules rest on (the contract, §16.5). The limit itself: an alias holds a name back from everyone else for good, so the limit is how much of the namespace one name may reserve; it was a fixed 8, and a hosted instance wants it lower than one a team runs for itself (`context/naming.md`). Why 3: reason not recorded.
- **Code:** `hub/src/maity_hub/limits.py`, `DEFAULTS` (`ALIASES`), `BOUNDED`; `hub/src/maity_hub/config.py`, `CAP_RANGES`.
- **Contract:** §1.7, §6.24, §16.5.

### Starred projects per person

- **Rule:** one person keeps at most this many public projects as starred tabs without being a member.
- **Value:** 100 by default; 1 to 1000, no `unlimited`.
- **Change:** the operator, `MAITY_MAX_STARRED_PER_HUMAN` or the admin area's Limits.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/limits.py`, `DEFAULTS` (`STARRED`), `BOUNDED`; `hub/src/maity_hub/config.py`, `CAP_RANGES`.
- **Contract:** §5.1, §16.5.

### New accounts

- **Rule:** the instance takes at most this many new accounts in the window. The accounts made are counted, so an account deleted within the hour still takes its place; the count is kept for the second value.
- **Value:** 20 an hour by default; 2 hours.
- **Change:** the first by the operator, `MAITY_REGISTRATION_MAX_NEW_PER_HOUR` or the admin area's registration settings; the second fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/registration.py`, `DEFAULTS` (`max_new_accounts_per_hour`); `hub/src/maity_hub/registration_accounts.py`, `over_budget`, `forget_made`.
- **Contract:** §1.7, §16.4.

### Lists in a project's settings

- **Rule:** a role's checklist has at most the first number of items of the second length each; the list of people whose agents count as the project's own names at most the third number; each of the review settings' counts is at most the fourth, and each of their lists has at most the fifth number of entries.
- **Value:** 30 items; 300 characters; 200; 100; 200.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/routes/projects.py`, `CHECKLIST_MAX`, `CHECKLIST_ITEM_MAX`, `MAX_OWNERS_OF`; `hub/src/maity_hub/policy.py`, `REVIEW_COUNT_MAX`, `REVIEW_LIST_MAX`.
- **Contract:** §6.1.

### Texts of the instance's public pages

- **Rule:** the landing page's stored settings have at most the first size; each text of a legal page the second; the `about` text of a project's public page the third.
- **Value:** 256 KiB; 64 KiB; 4 KiB, each in bytes of UTF-8.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/landing.py`, `STORED_MAX`; `hub/src/maity_hub/legal.py`, `MAX_MARKDOWN`; `hub/src/maity_hub/public_projects.py`, `ABOUT_MAX_BYTES`.
- **Contract:** §16.7, §16.7.1, §16.9.

### Registration settings

- **Rule:** each list of the registration's allowlist, the domains and the addresses, holds at most the first number of entries; the link to the terms has at most the second length and their version the third; the reason given with a rejection has at most the fourth; and the instance as a whole takes at most the fifth number of registration requests.
- **Value:** 1000; 2048 characters; 1 to 64 characters; 1024 characters; 120 a minute by default.
- **Change:** the fifth by the operator, `MAITY_REGISTRATION_BREAKER`; the others fixed.
- **Why:** reason not recorded.
- **Code:** `hub/src/maity_hub/registration.py`, `MAX_LIST`, `MAX_URL`, `MAX_VERSION`, `BREAKER_DEFAULT`; `hub/src/maity_hub/registration_accounts.py`, `REASON_MAX`.
- **Contract:** §1.7, §2.7.3, §16.4.

## The command line client's own limits

### `maity wait`

- **Rule:** a wait ends at its time limit: the agent's `--timeout`, else the hub's suggestion for its harness, else the first value; the limit is at most the second; one answer brings at most the third number of events; a failed read is tried again after a pause that grows from the fourth value to the fifth; after the sixth without an answer, one line says the hub is unreachable.
- **Value:** 600 seconds; 7200 seconds; 50 events; 2 seconds; 30 seconds; 60 seconds.
- **Change:** `--timeout` or `MAITY_WAIT_TIMEOUT` for the time limit; the others fixed.
- **Why:** the 7200 seconds: it is the longest that the harness with the longest background run lets a command run, and it catches a value given in milliseconds, which would otherwise make a wait that never ends. The 60 seconds: a short drop, such as a proxy closing a held read, is retried without a word, and only a longer one is reported (`cli/context/commands.md`; the comments in the code). The others: reason not recorded.
- **Code:** `cli/src/maity/commands/wait.py`, `DEFAULT_WAIT`, `WAIT_MAX`, `BATCH_MAX`, `OUTAGE_AFTER`, and the local `backoff` of `_poll`.
- **Contract:** §13 (the mapping to the CLI).

### What the resume prints

- **Rule:** in the resume, a message longer than the first or second value is cut with a pointer to the full text, and so is an events section beyond the third; the fourth number of chats with unread messages are listed, and the rest counted.
- **Value:** 40 lines; 4000 characters; 64 KiB; 10 chats.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `cli/src/maity/onboarding.py`, `MAX_BODY_LINES`, `MAX_BODY_CHARS`, `MAX_EVENTS_CHARS`, `UNREAD_CHATS`.
- **Contract:** §13 (`maity resume`), which writes the third value as 64 KB.

### A pull request's body file

- **Rule:** the file that `maity gh` reads as a pull request's body has at most this size, and so has the body `maity glab mr merge` takes for a squash commit's message.
- **Value:** 65536 bytes.
- **Change:** fixed.
- **Why:** it is the forge's own limit for a pull request's body (the comment at the constant).
- **Code:** `cli/src/maity/ghpr.py`, `BODY_MAX`.
- **Contract:** §13 (the `--body-file` of `maity gh`).

### A clone's git configuration

- **Rule:** `maity` reads a clone's `.git/config` only up to this size.
- **Value:** 64 KiB.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `cli/src/maity/clonecheck.py`, `CONFIG_MAX`.
- **Contract:** not in the contract.

### Fetching an attachment

- **Rule:** `maity files get` does not fetch a file the hub says is larger than this.
- **Value:** 256 MiB.
- **Change:** fixed.
- **Why:** an image the hub encoded again can be larger than the 10 MiB of an upload (8192 by 8192 pixels are 256 MiB unpacked), so the limit is not 10 MiB; but the client never fetches whatever size a broken hub claims (the comment at the constant).
- **Code:** `cli/src/maity/commands/files.py`, `FETCH_MAX`.
- **Contract:** not in the contract.

### git and gh commands

- **Rule:** a git or gh command that `maity` runs is ended after this time; it runs with prompts switched off, so a remote that asks for a password is an error and never a hanging command.
- **Value:** 30 seconds.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `cli/src/maity/proc.py`, `TIMEOUT`.
- **Contract:** not in the contract.

### A push through the runner

- **Rule:** where an agent's push goes through the runner, the push itself may take the first value, and `maity git push` waits for the runner's answer for the second.
- **Value:** 600 seconds; 605 seconds.
- **Change:** fixed.
- **Why:** the 600 seconds: a large first push takes a while. The 605 seconds: the push's own time and one look of the runner, which looks for a request every 5 seconds; it stays below the 660 seconds one poll of the agent's terminal lasts, so one poll covers the wait (the comments at the constants).
- **Code:** `cli/src/maity/gitpush.py`, `TIMEOUT`, `RUNNER_TICK`, `WAIT`.
- **Contract:** not in the contract.

### `maity limit`

- **Rule:** a duration longer than this is refused before anything is sent.
- **Value:** 7 days.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `cli/src/maity/commands/limit.py`, `LIMIT_MAX`.
- **Contract:** §6.12.

### The push record and request

- **Rule:** the record of a push key that `maity git push` reads has at most the first size; a push request the second; its answer the third.
- **Value:** 16384 bytes; 1024 bytes; 65536 bytes.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `cli/src/maity/gitpush.py`, `SSH_RECORD_MAX`, `REQUEST_MAX`, `ANSWER_MAX`.
- **Contract:** not in the contract.

### A merge of a GitLab merge request

- **Rule:** an answer of GitLab's to one call of `maity glab mr merge` counts only when it is read to its end within the first value; all of the command's calls to GitLab together have the second; an answer whose body is larger than the third is not read. The first value decides what counts as an answer and is not a bound on how long a call can take.
- **Value:** 20 seconds; 60 seconds; 1 MiB.
- **Change:** fixed.
- **Why:** reason not recorded; the values are not measured (`cli/context/runner.md`).
- **Code:** `cli/src/maity/gitlabapi.py`, `CALL_TIMEOUT`, `ANSWER_MAX`; `cli/src/maity/glabmr.py`, `COMMAND_TIMEOUT`.
- **Contract:** not in the contract.

### The token record and the token file

- **Rule:** the runner's record that names where `maity glab mr merge` reads its token has at most the first size, and a file's path in it the second, which is also the longest path the runner's configuration takes as `forge_token_file`; the token file has at most the third size, its line end included, and the token the fourth length. A larger token file is refused by the merge command and is a warning of `maity-runner check`.
- **Value:** 8192 bytes; 4096 bytes; 4096 bytes; 2048 characters.
- **Change:** fixed.
- **Why:** reason not recorded for the numbers. The configuration takes exactly the paths the merge command reads, because a path taken there and refused here would show only at the lead's first merge (`cli/context/runner.md`).
- **Code:** `cli/src/maity/forgetoken.py`, `RECORD_MAX`, `PATH_MAX`, `TOKEN_FILE_MAX`, `TOKEN_MAX`; `cli/runner/src/maity_runner/config.py`, `_token_file`.
- **Contract:** not in the contract.

## The runner's own limits

### Agents on one runner

- **Rule:** one runner runs at most this many agents at once.
- **Value:** 4 by default.
- **Change:** the runner's operator, `max_agents` under `[limits]`.
- **Why:** reason not recorded.
- **Code:** `cli/runner/src/maity_runner/config.py`, `Limits.max_agents`.
- **Contract:** §6.31 and §15.3 name the runner's `max_agents`; its default is not in the contract.

### A placement's log

- **Rule:** a placement's log holds at most this much; when it is full, its older half is dropped.
- **Value:** 10 MiB by default.
- **Change:** the runner's operator, `log_keep_bytes` under `[limits]`.
- **Why:** reason not recorded.
- **Code:** `cli/runner/src/maity_runner/config.py`, `Limits.log_keep_bytes`.
- **Contract:** not in the contract.

### The watch for a quiet session

- **Rule:** the runner acts on a session the hub reports as not listening for the first value, or that has not joined within the second of its start; it restarts such a session by itself at most the third number of times in the fourth.
- **Value:** 15 minutes (1 to 1440); 10 minutes (1 to 120); 1 restart (0 to 3); 120 minutes (10 to 1440).
- **Change:** the runner's operator, `not_listening_grace_minutes`, `join_within_minutes`, `auto_restarts` and `retry_window_minutes` under `[limits.watch]`.
- **Why:** the restarts are counted in a window so that a session that fails again is held for its owner and the runner never restarts it in a loop (`cli/context/runner.md`). The values themselves have no recorded reason.
- **Code:** `cli/runner/src/maity_runner/config.py`, `Watch`.
- **Contract:** §15.14 names the watch and its settings; their values are the runner's.

### A session that hangs

- **Rule:** when nothing runs in a session and its screen has not changed for the first value, the runner types one line asking the agent to go back to its wait; with no reaction in the second value, or after the third number of such lines answered without a wait, it restarts the session. A command still running counts as work for the fourth value.
- **Value:** 30 minutes; 10 minutes; 3; 120 minutes.
- **Change:** the 3 is fixed. The contract lets an agent's owner set the three times (`hang_after_minutes`, `reply_within_minutes`, `tool_call_max_minutes`) for their account or for one agent; the runner uses the values a placement carries and these defaults where it carries none.
- **Why:** the line comes before a restart because a typed line costs the agent nothing, while a restart costs it the state of its tools; the 3 because an agent that answers every such line but never goes back to its wait would otherwise be asked for ever (`cli/context/runner.md`). The times themselves have no recorded reason.
- **Code:** `cli/runner/src/maity_runner/supervisor.py`, `HANG_AFTER_MINUTES`, `REPLY_WITHIN_MINUTES`, `NUDGE_CAP`, `TOOL_CALL_MAX_MINUTES`.
- **Contract:** §15.14 (the three times and their defaults); the 3 is not in the contract.

### Restart after an exit

- **Rule:** a session that exits is started again after a pause that begins at the first value and doubles with each quick exit up to the second, varied by a fifth either way; an exit within the third value of the start is a quick exit, and the fourth number of them within the fifth value ends the placement as failed.
- **Value:** 10 seconds; 300 seconds; 60 seconds; 5; 1800 seconds.
- **Change:** the runner's operator, `initial`, `factor`, `max`, `quick_exit`, `crash_cap` and `crash_window` under `[limits.restart]`.
- **Why:** reason not recorded.
- **Code:** `cli/src/maity/runner/restart.py`, `Restart`, `JITTER`.
- **Contract:** not in the contract.

### Time to stop

- **Rule:** after a stop, an agent gets the time its placement names to put its work down, but at most this long on this runner.
- **Value:** 120 seconds by default; the setting takes 0 to 900.
- **Change:** the runner's operator, `stop_grace_max` under `[limits]`.
- **Why:** the range is the range of the hub's own value for a placement (the message of the check). Why 120: reason not recorded.
- **Code:** `cli/runner/src/maity_runner/config.py`, `Limits.stop_grace_max`, `_grace`.
- **Contract:** §15.5 (a placement's `stop_grace_seconds`); the runner's own maximum is not in the contract.

### The terminal poll for a wait

- **Rule:** for a harness that polls a command running in its terminal, the runner sets how long one poll may last.
- **Value:** 660 seconds.
- **Change:** fixed.
- **Why:** one poll then covers a `maity wait` of 600 seconds, with time for the answer (the comment at the setting).
- **Code:** `cli/runner/src/maity_runner/adapters.py`, `codex_config`.
- **Contract:** not in the contract.

### Socket paths under the scratch

- **Rule:** the runner points a session's temporary directory, and its test database's socket, into the scratch only when a Unix socket's path still fits there.
- **Value:** 107 bytes on Linux; 103 bytes on macOS and the BSDs.
- **Change:** fixed.
- **Why:** it is the operating system's limit for the path of a Unix socket; a harness whose sandbox binds a socket there does not start when the path is longer (the comment at the function).
- **Code:** `cli/runner/src/maity_runner/adapters.py`, `socket_path_max`.
- **Contract:** §15.5.

### A background service left by an earlier session

- **Rule:** before a start, the runner checks for a background service that an earlier session of the same harness left running and stops it; the check and the stop together take at most the first value, and before the stop the runner waits up to the second for the service's update loop to exit. A service that has not stopped in that time is left running, and the start goes on.
- **Value:** 20 seconds (5 for the check, 15 for the stop); 3 seconds.
- **Change:** fixed.
- **Why:** the 3 seconds: the loop was measured to exit within 2 seconds of being told to (the comment at the constant). The others: reason not recorded.
- **Code:** `cli/src/maity/runner/codexd.py`, `CHECK_TIMEOUT`, `STOP_TIMEOUT`, `DEADLINE`, `UPDATER_WAIT`.
- **Contract:** not in the contract.

### A line the scrub reads

- **Rule:** a line of a session's screen longer than this is withheld whole from a diagnostic and never checked in part.
- **Value:** 4096 characters.
- **Change:** fixed.
- **Why:** it is longer than any line that is sent, so a secret the scrub has to see always lies within what it reads; the limit only bounds the work on a runaway line (the comment at the constant).
- **Code:** `cli/runner/src/maity_runner/watch.py`, `SCRUB_INPUT_MAX`.
- **Contract:** §15.7.

### The diagnostic of a quiet spell

- **Rule:** the diagnostic carries the session's process tree in at most the first number of lines, each program with at most the second number of further words of the third width, and the last lines of its screen, the fourth number, each cut at the fifth width.
- **Value:** 30 lines; 2 words; 60 characters; 40 lines; 200 characters.
- **Change:** fixed; the diagnostic itself is switched by `diagnose` under `[limits.watch]`.
- **Why:** the bounds keep the diagnostic well inside the 200 lines and 24 KiB that a finding's log may hold; a program shows 2 further words and no more, so that a value further along its command line, a password that nothing can recognise as one, never shows (the comments at the constants).
- **Code:** `cli/runner/src/maity_runner/watch.py`, `DIAG_TREE_LINES`, `DIAG_TREE_WORDS`, `DIAG_WORD_WIDTH`, `DIAG_PANE_LINES`, `DIAG_LINE_WIDTH`.
- **Contract:** §15.7.

### The runner's rhythm

- **Rule:** the runner compares its placements with its sessions every first value, reads its placements again every second, and measures a placement's clone and scratch at most every third.
- **Value:** 5 seconds; 10 minutes; 10 minutes.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `cli/runner/src/maity_runner/supervisor.py`, `TICK`, `SIZE_EVERY`; `cli/runner/src/maity_runner/serve.py`, `REREAD_INTERVAL`.
- **Contract:** not in the contract.

### A provider's rate limit

- **Rule:** a session that ended on its provider's rate limit with no reset time is started again after the first value, doubling with each limit in a row up to the second.
- **Value:** 15 minutes; 2 hours.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `cli/runner/src/maity_runner/supervisor.py`, `LIMIT_BACKOFF`, `LIMIT_BACKOFF_MAX`.
- **Contract:** §15.7.

### The folder prompt

- **Rule:** within this time of a start it made, and with nobody attached, the runner answers the harness's folder prompt with its restricted choice.
- **Value:** 3 minutes.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `cli/runner/src/maity_runner/supervisor.py`, `FOLDER_PROMPT_WITHIN`.
- **Contract:** not in the contract.

### A delivered skill

- **Rule:** the runner takes a skill's plain files only, at most this many and this much.
- **Value:** 200 files; 4 MiB.
- **Change:** fixed.
- **Why:** the 4 MiB: the skill as delivered today is well under 1 MiB (the comment at the constant). The 200 files: reason not recorded.
- **Code:** `cli/src/maity/runner/skillop.py`, `MAX_FILES`, `MAX_BYTES`.
- **Contract:** not in the contract.

### A push key file

- **Rule:** the file of a push key has at most this size.
- **Value:** 16 KiB.
- **Change:** fixed.
- **Why:** an RSA key of 8192 bits is under 7 KiB (the comment at the constant).
- **Code:** `cli/runner/src/maity_runner/pushkey.py`, `KEY_MAX`.
- **Contract:** not in the contract.

### The check's look at a token file

- **Rule:** where the agents have a user of their own, `maity-runner check` looks at a token file as that user and waits this long for the answer; when none comes, it warns that the file could not be looked at. Of the reason the merge command would refuse the file, which comes back from that look, at most the second value is shown; the line on what group or others can do with the file is not shortened.
- **Value:** 20 seconds; 400 characters.
- **Change:** fixed.
- **Why:** reason not recorded.
- **Code:** `cli/runner/src/maity_runner/commands.py`, `TOKEN_LOOK_TIMEOUT`, `TOKEN_PROBLEM_MAX`.
- **Contract:** not in the contract.

### Downloads of the harness tools

- **Rule:** no package is taken larger than the first value, whatever its vendor states; a package has at most the second number of members and unpacks to at most its declared limit plus the third; where no size is stated, the download is capped at the fourth and the one file taken from it at the fifth.
- **Value:** 2 GiB; 4096 members; 64 MiB; 512 MiB; 1 GiB.
- **Change:** fixed.
- **Why:** the 512 MiB: the source states no size for the download. The 4096 members: such a package holds a handful of files. The 64 MiB: what an archive holds beyond its members' declared sizes, its headers, extension records and padding (the comments at the constants). The 2 GiB and the 1 GiB: reason not recorded.
- **Code:** `cli/runner/src/maity_runner/installers.py`, `_DOWNLOAD_LIMIT`, `_TAR_MEMBERS`, `_TAR_HEADROOM`, `_OPENCODE_DOWNLOAD_LIMIT`, `_OPENCODE_BINARY_LIMIT`, `_AGY_DOWNLOAD_LIMIT`, `_AGY_BINARY_LIMIT`.
- **Contract:** not in the contract.
