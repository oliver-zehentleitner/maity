# Decision model

Why the hub's call to an owner's decision model (§11.9,
`decision_model.py`) is built the way it is. The agent chat and its
firewall are decided in the root context's `chat.md`.

## A backslash the author typed stays text in the model's copy

**Id:** b94c6188-955c-4c3f-b93e-b7fd6e2bee41
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** lead's ruling on card tsk-ga3pda67rq2x, 2026-12-29
**See:** https://github.com/oliver-zehentleitner/maity — 04f0eee2-838a-421d-9389-3946af25baa3 — as of 2026-12-29
**Revisit when:** §11.9's rule for the escaped copy names the backslash, or anything comes to decode the escaped copy

`decision_model.escape` writes each character that does not show as
`\u{…}` (its code point in lower-case hexadecimal) and leaves every other
character as it is, a literal `\` included. A typed `\u{200b}` reaches
the model as those eight characters, the same as an escaped zero-width
space would. §11.9 ("What is sent") names the characters it escapes and
says nothing about a backslash.

**Reason:** the escapes are there to make hidden characters visible to
the model, not to give the text an encoding that can be decoded: nothing
decodes the copy, and what is delivered is the message as written. The
model only answers deliver or hold and the verdict parser is strict, so
a look-alike escape can at most make the model see what looks like a
hidden character, which is visible text anyway. Escaping the backslash
would change every ordinary text with one (paths, code) that the model
judges.

**Rejected alternative:** escaping `\` as `\\` or `\u{5c}`: the copy would
be reversible, but nothing reads it back, and the model would judge a
text that differs from what the agent would read.

The decisions form (the entry below) sends the same escaped copy as its
`state`, so this holds for JEV as for the chat form; there the answer is
a probability against a threshold instead of a verdict, and a look-alike
escape can no more than in the chat form make the model see something
hidden that is not.

## JEV is asked on the decisions API, fail-closed at a threshold of 0.9; an owner's own endpoint keeps the chat form

**Id:** 9547a1b2-19cd-4528-9dc1-182cd37e9986
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** an owner ruling of 2026-12-29 on card tsk-ga3pda67rq2x, relayed by the lead with the lead's probes of the router; the threshold's name and parsing, the refusal's mapping and the per-entry `form` are this change's reading
**See:** https://github.com/oliver-zehentleitner/maity — 04f0eee2-838a-421d-9389-3946af25baa3 — as of 2026-12-29
**Revisit when:** a second entry of the list is asked in another form, the router's decisions API changes its answer's shape, or JEV's long-context limit falls below what `TEXT_MAX` lets through

An entry of the shipped list carries a `form` (`decision_models.json`,
`Model.form`); JEV's is `decisions`. That form posts to
`{endpoint}/decisions` with the escaped text as `state`, no delimiter
around it, and one question, `harmless`, of type `noul`, whose
`instructions` are a pinned statement that is true when the message is
harmless (`decision_model.STATEMENT`, word for word in §11.9). The
model's `noul` is then the probability that the message is harmless,
and only a `noul` from `MAITY_DECISION_MODEL_THRESHOLD` on (default
0.9, above 0 and at most 1) delivers. A refusal is a `hold`: the model
answered and did not say yes, so the call writes no failure and the test
call stores the model. Every shape the hub cannot read (no `answers`, no
`harmless`, another type, a noul missing, `true`, outside 0 to 1, an
`error` beside the answers, a key twice) is `malformed`, and every
status that is not `200` keeps the codes the chat form has (`refused`
for 401 and 403, `status` otherwise, the status on the outcome). An
endpoint of the owner's own (`custom`) keeps the chat form, the only
form §11.9 had for it.

**Reason:** JEV is a decisions model and no chat model: the router
answers a chat completion for it with `400`, so the chat form that was
built first could never have delivered a message through JEV. The
decisions form asks exactly one question and returns a number, which
suits the one question §11.9 has; the threshold makes "certainly
harmless" a number the operator can set, and everything short of a
readable yes holds the message for its owner, as §11.9 wants of every
outcome that is not a yes. The state needs no delimiter because the
question is a field of its own, so nothing in the text stands where the
question stands; the escapes stay, so hidden characters stay visible.
A refusal as `hold`, not `malformed`, because it is an answer about this
one text, like a `403` for one text, and failing the test call on it
would refuse a working model over the sample text.

**Rejected alternatives:**
- JEV on `chat/completions` with the instruction and a JSON verdict (the
  form built first): the router refuses it with `400` for JEV.
- One form for every entry and for `custom` (the contract's earlier
  reading that the question is the same for every model, 04f0eee2): an
  owner's own endpoint speaks chat completions, JEV does not; the one
  question stays the hub's, asked in each form's own words.
- A refusal as `malformed`: it would write a failure and refuse a
  `PUT` for an answer that is the model declining to say yes. Alternatives
  beyond these two for the refusal: unknown.
- A threshold fixed in code: the ruling asked for a setting next to the
  model, so an operator can be stricter without a release.
