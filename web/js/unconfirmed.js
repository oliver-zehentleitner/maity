// Unconfirmed accounts (docs/api.md §2.11.4, tsk-y6y2m7hb3sgc part 4 PR3): an account made from
// GitHub or GitLab under `open` is usable at once, its address confirmed later by the mail's link
// or code within 7 days. `member.address_confirmation` of GET /me (`{address, deadline}`, the
// address null once another account claimed it) is what every part here stands on:
//   - the banner at the top of every page, with the address, the deadline, Enter the code, Send
//     the mail again and Use another address; after `address_taken` "enter another one";
//   - the link /account/confirm-address#<token>, posted from the page in the account's own
//     session; opened signed out it goes to the login page with the token kept in the fragment
//     and in this page, never in a request line, and confirms after the sign-in (the owner's
//     decision req-jtr733a4gr5p, (2)), a provider's too, for which the tab stores it a while; in
//     an enrolment session (§2.8.5) it confirms before the setup, which it leads on to;
//   - the two ways out of a `via: email` second-factor session (another address, or the
//     account's deletion, each with the password), drawn by js/second-factor.js;
//   - the same block on the one page of an account that waits for approval (§2.7.5).
// The refusal `address_unconfirmed` is said in words everywhere (js/errors.js); nothing else is
// held back here: the account stays usable (req-jtr733a4gr5p, (3)).
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatTime } = M.dom;
  const LINK = "/account/confirm-address";
  // The link's token between the signed-out redirect, the sign-in and the confirm: read once from
  // the address, then held here, as the device code is (js/device-sign-in.js).
  let held = null;
  // A sign-in at GitHub or GitLab leaves the document, and with it `held`: for that round trip
  // alone the token waits in this tab's sessionStorage, under one key with the time it was put
  // there, written only when that sign-in starts from the login page the link led to, read and
  // removed in one step at the link, void after 15 minutes, and removed at a password sign-in,
  // at the sign-out and at the confirm (a void one at every start, too). An enrolment session
  // after that sign-in lands at `/`, where the router sees it waiting (waiting()) and draws the
  // link's page, which takes it. Never in a query, `next` or a log (the lead's ruling, hub
  // message seq 330888; web/context/account.md, 5b9e1d47-2c8a-4f63-a0d1-7e4c93b2f6a8).
  const STORED = "maity.confirm-address";
  const STORED_FOR = 15 * 60 * 1000;
  function unstore() {
    try { window.sessionStorage.removeItem(STORED); } catch (err) { /* no storage: nothing kept */ }
  }
  // The provider's sign-in starts (js/device-sign-in.js) with `next`: the token held kept for it.
  function keepForProvider(next) {
    if (next !== LINK || !held) return;
    try { window.sessionStorage.setItem(STORED, JSON.stringify({ token: held, at: Date.now() })); } catch (err) { /* the code from the mail then */ }
  }
  // The stored value as it stands: undefined when none (or no storage), null when not ours or
  // older than 15 minutes, else its token.
  function readStored() {
    let raw = null;
    try { raw = window.sessionStorage.getItem(STORED); } catch (err) { return undefined; }
    if (raw === null) return undefined;
    try {
      const v = JSON.parse(raw);
      const age = v && typeof v.at === "number" ? Date.now() - v.at : -1;
      return v && typeof v.token === "string" && v.token && age >= 0 && age < STORED_FOR ? v.token : null;
    } catch (err) { return null; }
  }
  // The stored token, read and removed in one step; null when none, not ours or older than 15 minutes.
  function takeStored() {
    const token = readStored();
    if (token === undefined) return null;
    unstore();
    return token;
  }
  // A void value (not ours, or older than 15 minutes) removed, a fresh one left for the link: at
  // every start of the dashboard, so a tab left open does not keep one until it closes.
  function sweep() {
    if (readStored() === null) unstore();
  }
  // A fresh stored token waits for the link's page, which takes it (an enrolment session after a
  // provider's sign-in lands at `/`, §2.8.5): read, not removed; a void one is removed.
  function waiting() {
    sweep();
    return typeof readStored() === "string";
  }
  sweep();
  // A sign-out: neither the held token nor the stored one stays for the next person in this tab.
  function forget() { held = null; unstore(); }

  const isLink = () => M.route.current().path === LINK;

  // The token in the address: the fragment over http(s), which no browser sends to a server; in
  // fixture mode the fragment holds the route, so the token is its query there.
  function inAddress() {
    const at = M.route.current();
    return (M.route.fixture ? at.query.get("token") : at.fragment) || null;
  }

  // The token for the confirm: the address's, else the one held, else the one stored for a
  // provider's sign-in; read once, then gone from the address, from this page and from the tab.
  function takeToken() {
    const stored = takeStored();
    const token = (isLink() && inAddress()) || held || (isLink() ? stored : null);
    held = null;
    if (isLink()) M.route.dropFragment();
    return token;
  }

  // The link opened without a session: to the login page, next the link's path alone (the hub
  // checks next, and the token never goes to it), the token kept in the fragment over http(s), so
  // that a reload of the login page keeps it, and in this page. Then the login draws.
  function toSignIn() {
    const token = inAddress();
    if (token) held = token;
    // quiet: the address changes without a drawing, the fragment kept (js/route.js).
    M.route.go("/login?next=" + encodeURIComponent(LINK), { replace: true, quiet: true });
  }

  // The login page drawn with the link as its next (a reload of it, too): its fragment is the
  // token, held for the confirm. True when the login page leads to the link.
  function atLogin(next) {
    if (next !== LINK) return false;
    const fragment = M.route.fixture ? null : M.route.current().fragment;
    if (fragment) held = fragment;
    return true;
  }

  // Signed in, on to the link: over http(s) the login page's fragment goes along (quiet, then the
  // caller draws). True when it went.
  function carry(next) {
    if (next !== LINK) return false;
    M.route.go(LINK, { replace: true, quiet: true });
    return true;
  }

  // A password sign-in from the link's login page that must set the factor up first (§2.8.5):
  // the hub answers no next, so the page goes on to the link itself while it holds the token
  // (in the page, never in a query or next); the link's page confirms, then leads to the setup.
  // True when it went (quiet, then the caller draws).
  function carryToEnrolment(next) {
    return !!held && carry(next);
  }

  // The hub's refusals of the confirm, of sending again and of the deletion, each a sentence of
  // its own (§2.11.4); any other refusal as it came. call: "send" or "confirm", the call refused,
  // since a `rate_limited` names no limit: sending again is 3 a day per account, the confirm 10 a
  // minute per source address (§2.11.7), its wait in Retry-After; the deletion's as it came.
  function said(err, waiting, call) {
    const fields = M.dom.invalidFields(err) || {};
    const reason = err && err.details && err.details.reason;
    const own = (message) => ({ message, own: true });
    if (fields.code === "mismatch") return own(M.t("unconfirmed.refused.mismatch"));
    if (fields.password) return own(M.t("unconfirmed.refused.password"));
    if (fields.address === "required") return own(M.t("unconfirmed.refused.address_required"));
    if (fields.address) return own(M.t("unconfirmed.refused.address_invalid"));
    if (fields.confirm) return own(M.t("unconfirmed.refused.handle"));
    if (reason === "address_taken") return own(M.t("unconfirmed.refused.taken"));
    if (reason === "address_confirmed") return own(M.t("unconfirmed.refused.confirmed"));
    if (err && err.code === "not_found") {
      const past = waiting && waiting.deadline && Date.parse(waiting.deadline) <= M.api.now();
      return own(past ? M.t("unconfirmed.refused.past") : M.t("unconfirmed.refused.gone"));
    }
    if (err && err.code === "rate_limited" && call === "send") return own(M.t("unconfirmed.refused.rate"));
    if (err && err.code === "rate_limited" && call === "confirm") {
      return own(M.t("unconfirmed.refused.tries", { minutes: M.secondFactor.minutes(err.details && err.details.retry_after) }));
    }
    return err;
  }
  // The refusal as one line: its own sentence, or the hub's words in `sentence` ("Not sent: …").
  function told(err, waiting, sentence, call) {
    const s = said(err, waiting, call);
    return s.own ? s.message : M.reasonIn(sentence, s.message);
  }

  // One small form: its fields, a submit, and its own error line, which says the refusal.
  function inlineForm(cls, fields, label, onSubmit) {
    const error = h("p", { class: "field-error", role: "alert" });
    const submit = h("button", { type: "submit", class: "small" }, label);
    const form = h("form", {
      class: "unconfirmed-form inline-form " + cls,
      novalidate: true,
      onsubmit: async (e) => {
        e.preventDefault();
        error.textContent = "";
        const empty = fields.find((f) => !f.input.value.trim());
        if (empty) { empty.input.focus(); return; }
        submit.disabled = true;
        try {
          await onSubmit(error);
        } finally {
          submit.disabled = false;
        }
      },
    }, fields.map((f) => [h("label", { for: f.input.id }, f.label), f.input]), submit, error);
    form.focusFirst = () => window.setTimeout(() => fields[0].input.focus(), 0);
    return form;
  }
  const field = (id, label, attrs) => ({ label, input: h("input", Object.assign({ id }, attrs)) });

  // The block of the banner and of the pending page: what the account waits for, and the three
  // ways on. o: { ctx (its me is kept current), confirmed() once the address is confirmed, idp }.
  function panel(waiting, o) {
    const box = h("div", { class: "flag unconfirmed-panel" });
    const status = M.statusLine();
    const slot = h("div", { class: "unconfirmed-forms" });
    const idp = o.idp || "unconfirmed";
    let now = waiting;
    const keep = (value) => { now = value; if (o.ctx && o.ctx.me) o.ctx.me.address_confirmation = value; };

    function codeForm() {
      const code = field(idp + "-code", M.t("unconfirmed.code.label"), { autocomplete: "one-time-code", inputmode: "numeric", spellcheck: "false" });
      return inlineForm("unconfirmed-code", [code], M.t("unconfirmed.code.submit"), async (error) => {
        status.busy(M.t("unconfirmed.confirming"));
        try {
          await M.api.post("/me/address-confirmation/confirm", { code: code.input.value.replace(/\s+/g, "") });
        } catch (err) {
          status.done();
          error.textContent = said(err, now, "confirm").message;
          if (err.details && err.details.reason === "address_taken") { keep(Object.assign({}, now, { address: null })); draw(); }
          code.input.value = "";
          code.input.focus();
          return;
        }
        keep(null);
        unstore();
        o.confirmed();
      });
    }

    function addressForm() {
      const address = field(idp + "-address", M.t("unconfirmed.address.label"), { type: "email", autocomplete: "email", spellcheck: "false" });
      return inlineForm("unconfirmed-address", [address], M.t("unconfirmed.address.submit"), async (error) => {
        await send(address.input.value.trim(), error);
      });
    }

    // Send the mail again, with another address where one is given (§2.11.4): 202, the same for
    // every address; the answer is what GET /me shows next.
    async function send(address, error) {
      status.busy(M.t("unconfirmed.sending"));
      let answer;
      try {
        answer = await M.api.post("/me/address-confirmation", address ? { address } : {});
      } catch (err) {
        if (error) { status.done(); error.textContent = said(err, now, "send").message; } else status.fail("", { message: told(err, now, M.t("unconfirmed.not_sent"), "send") });
        return;
      }
      keep((answer && answer.address_confirmation) || Object.assign({}, now, address ? { address } : null));
      draw();
      status.ok(M.t("unconfirmed.sent", { address: now.address || address || "" }));
    }

    function open(form) {
      append(clear(slot), form);
      form.focusFirst();
    }

    function draw() {
      const deadline = formatTime(now.deadline);
      const taken = !now.address;
      clear(box);
      append(box,
        h("p", null, taken ? M.t("unconfirmed.banner.taken", { deadline }) : M.t("unconfirmed.banner.sent", { address: now.address, deadline })),
        taken ? null : h("div", { class: "actions" },
          h("button", { type: "button", class: "small", onclick: () => open(codeForm()) }, M.t("unconfirmed.enter_code")), " ",
          h("button", { type: "button", class: "small", onclick: () => send(null, null) }, M.t("unconfirmed.send_again")), " ",
          h("button", { type: "button", class: "small", onclick: () => open(addressForm()) }, M.t("unconfirmed.other_address"))),
        slot, status.el);
      clear(slot);
      // After address_taken there is nothing to send again to: the form for another one stands open.
      if (taken) append(slot, addressForm());
    }
    draw();
    return box;
  }

  // The banner at the top of every page of an unconfirmed account (§2.11.4), drawn from GET /me's
  // member, which the page has read already: no read of its own. Null for every other account,
  // and on the link's own page, which says it there.
  function banner(ctx) {
    const waiting = ctx && ctx.me && ctx.me.address_confirmation;
    if (!waiting || ctx.scope === "confirm-address") return null;
    const box = h("div", { class: "unconfirmed-banner", role: "region", "aria-label": M.t("unconfirmed.banner.label") });
    append(box, panel(waiting, { ctx, idp: "unconfirmed-banner",
      confirmed: () => append(clear(box), h("p", { class: "flag", role: "status" }, h("span", { class: "ok" }, M.t("unconfirmed.confirmed")))) }));
    return box;
  }

  // /account/confirm-address in a full session: the token posted with the account's own session,
  // then what the hub said. Without a token (opened again, or a provider's sign-in that took more
  // than 15 minutes), the code from the mail. Confirmed already: said so.
  async function confirmView(ctx, root) {
    const token = takeToken();
    const heading = h("h2", { tabindex: "-1" }, M.t("unconfirmed.confirm.title"));
    const box = h("section", { class: "confirm-address" }, heading);
    append(root, box);
    const toDashboard = () => h("p", null, h("a", { href: "/all" }, M.t("unconfirmed.confirm.to_dashboard")));
    const confirmed = () => append(box, h("p", { class: "send-status", role: "status" }, h("span", { class: "ok" }, M.t("unconfirmed.confirmed"))), toDashboard());
    const waiting = ctx.me && ctx.me.address_confirmation;
    if (!waiting) { append(box, h("p", null, M.t("unconfirmed.confirm.already")), toDashboard()); return; }
    const rest = () => append(box, panel(ctx.me.address_confirmation || waiting, { ctx, idp: "confirm-address",
      confirmed: () => { clear(box); append(box, heading); confirmed(); } }));
    if (!token || !waiting.address) {
      if (waiting.address) append(box, h("p", null, M.t("unconfirmed.confirm.no_token")));
      rest();
      return;
    }
    try {
      await M.api.post("/me/address-confirmation/confirm", { token });
    } catch (err) {
      append(box, h("p", { class: "send-status failed", role: "status" }, told(err, waiting, M.t("unconfirmed.not_confirmed"), "confirm")));
      if (err.details && err.details.reason === "address_confirmed") { ctx.me.address_confirmation = null; append(box, toDashboard()); return; }
      if (err.details && err.details.reason === "address_taken") ctx.me.address_confirmation = Object.assign({}, waiting, { address: null });
      rest();
      return;
    }
    ctx.me.address_confirmation = null;
    confirmed();
  }

  // /account/confirm-address in an enrolment session (§2.8.5, §2.11.4): the confirm works there,
  // so neither waits on the other, but GET /me does not, so the page knows no address or deadline.
  // The token posted, else the code from the mail; then on to the setup (toSetup), which the
  // session still owes.
  function enrolmentView(main, toSetup) {
    const token = takeToken();
    const heading = h("h2", { tabindex: "-1" }, M.t("unconfirmed.confirm.title"));
    const box = h("section", { class: "door confirm-address" }, heading);
    const onward = h("p", null, h("button", { type: "button", class: "btn btn-primary", onclick: toSetup }, M.t("security.enrol.title")));
    append(clear(main), box);
    const ok = (already) => {
      const words = already ? M.t("unconfirmed.confirm.already") : M.t("unconfirmed.confirmed");
      clear(box);
      append(box, heading, h("p", { class: "send-status", role: "status" }, h("span", { class: "ok" }, words)), onward);
    };
    const code = field("enrol-confirm-code", M.t("unconfirmed.code.label"), { autocomplete: "one-time-code", inputmode: "numeric", spellcheck: "false" });
    const form = inlineForm("unconfirmed-code", [code], M.t("unconfirmed.code.submit"), async (error) => {
      try {
        await M.api.post("/me/address-confirmation/confirm", { code: code.input.value.replace(/\s+/g, "") });
      } catch (err) {
        if (err.details && err.details.reason === "address_confirmed") { ok(true); return; }
        error.textContent = said(err, null, "confirm").message;
        code.input.value = "";
        code.input.focus();
        return;
      }
      ok(false);
    });
    const rest = (line) => append(box, line, form, onward);
    if (!token) { rest(h("p", null, M.t("unconfirmed.confirm.no_token"))); return Promise.resolve(); }
    const status = M.statusLine();
    append(box, status.el);
    status.busy(M.t("unconfirmed.confirming"));
    return M.api.post("/me/address-confirmation/confirm", { token }).then(() => ok(false), (err) => {
      if (err.details && err.details.reason === "address_confirmed") { ok(true); return; }
      status.fail("", { message: told(err, null, M.t("unconfirmed.not_confirmed"), "confirm") });
      rest(null);
    });
  }

  // The deletion of an unconfirmed account (§2.11.4, "Its own deletion"): at once, no mail. In a
  // `via: email` second-factor session the password in the body is the proof and nothing more is
  // asked; from a full session the hub asks for the password or a code first, which the step-up
  // asks in `slot`. Resolves once deleted (200 {deleted: true}).
  function deleteNow(body, slot) {
    return M.stepUp.run(() => M.api.post("/me/deletion", body), slot, M.t("unconfirmed.delete.what"));
  }

  // The two ways out of a `via: email` second-factor session of an unconfirmed account (§2.8.2,
  // §2.11.4): another address with the password, which gets the mail factor anew, and the
  // account's deletion with the handle and the password. After `address_taken` both stand open;
  // otherwise under "Wrong address, or no mail arrives?". o: { taken, replaced() after another
  // address, deleted() once the account is gone }.
  function wayOut(o) {
    const slot = h("div", { class: "step-up-slot", hidden: true });
    const address = field("sf-other-address", M.t("unconfirmed.address.label"), { type: "email", autocomplete: "email", spellcheck: "false" });
    const password = field("sf-other-password", M.t("unconfirmed.password.label"), { type: "password", autocomplete: "current-password" });
    const replaceStatus = M.statusLine();
    const replace = inlineForm("unconfirmed-replace", [address, password], M.t("unconfirmed.address.submit"), async (error) => {
      replaceStatus.busy(M.t("unconfirmed.sending"));
      try {
        await M.api.post("/me/address-confirmation", { address: address.input.value.trim(), password: password.input.value });
      } catch (err) {
        replaceStatus.done();
        error.textContent = err.code === "rate_limited" && err.details && err.details.retry_after
          ? M.t("sf.rate_limited", { minutes: M.secondFactor.minutes(err.details.retry_after) }) : said(err, null, "send").message;
        password.input.value = "";
        return;
      }
      replaceStatus.done();
      o.replaced(address.input.value.trim());
    });
    const handle = field("sf-delete-handle", M.t("unconfirmed.delete.handle"), { autocomplete: "username", spellcheck: "false", autocapitalize: "none" });
    const deletePassword = field("sf-delete-password", M.t("unconfirmed.password.label"), { type: "password", autocomplete: "current-password" });
    const deleteStatus = M.statusLine();
    const remove = inlineForm("unconfirmed-delete", [handle, deletePassword], M.t("unconfirmed.delete.submit"), async (error) => {
      deleteStatus.busy(M.t("unconfirmed.deleting"));
      try {
        await deleteNow({ confirm: handle.input.value.trim(), password: deletePassword.input.value }, slot);
      } catch (err) {
        deleteStatus.done();
        if (err.code !== "cancelled") error.textContent = said(err, null).message;
        deletePassword.input.value = "";
        return;
      }
      o.deleted();
    });
    const parts = [
      h("h3", null, M.t("unconfirmed.other_address")), h("p", { class: "hint" }, M.t("unconfirmed.other.hint")), replace, replaceStatus.el,
      h("h3", null, M.t("unconfirmed.delete.title")), h("p", { class: "hint" }, M.t("unconfirmed.delete.hint")), remove, slot, deleteStatus.el,
    ];
    if (o.taken) return h("section", { class: "unconfirmed-way-out" }, parts);
    return h("details", { class: "unconfirmed-way-out" }, h("summary", null, M.t("unconfirmed.way_out")), parts);
  }

  // The page after the account was deleted from a second-factor session: the session ended with
  // it; the start page is a page load the hub answers (§16.7).
  function deletedPage(main) {
    M.api.endSession();
    append(clear(main), h("section", { class: "door unconfirmed-deleted" },
      h("h2", null, M.t("unconfirmed.deleted")),
      h("p", null, h("a", { href: "/" }, M.t("unconfirmed.deleted.home")))));
  }

  // The part of the one page of an account that waits for approval (§2.7.5) while its address is
  // unconfirmed: it reaches the confirm, sending again and its own deletion (§2.11.4). token: the
  // link's, when the page was opened from it.
  function pendingPart(me, token, deleted) {
    const waiting = me.address_confirmation;
    if (!waiting) return null;
    const ctx = { me };
    const box = h("div", { class: "pending-unconfirmed" });
    const done = () => {
      clear(box);
      append(box, h("p", { class: "send-status", role: "status" }, h("span", { class: "ok" }, M.t("unconfirmed.confirmed"))));
      if (isLink()) M.route.go("/account/pending", { replace: true, quiet: true });
    };
    const slot = h("div", { class: "step-up-slot", hidden: true });
    const remove = M.dom.typedConfirm({
      id: "pending-delete-confirm",
      className: "account-delete inline-form",
      handle: me.handle,
      label: M.t("data.delete.confirm", { handle: "@" + me.handle }),
      button: M.t("unconfirmed.delete.submit"),
      busy: M.t("unconfirmed.deleting"),
      run: async () => {
        await deleteNow({ confirm: me.handle }, slot);
        deleted();
      },
      onError: (err, line) => {
        if (err.code === "cancelled") line.done();
        else line.fail("", { message: told(err, waiting, M.t("unconfirmed.not_deleted")) });
      },
    });
    append(box, panel(waiting, { ctx, idp: "pending", confirmed: done }),
      h("h3", null, M.t("unconfirmed.delete.title")), h("p", { class: "hint" }, M.t("unconfirmed.delete.hint")), remove, slot);
    if (token && waiting.address) {
      const status = M.statusLine();
      append(box, status.el);
      status.busy(M.t("unconfirmed.confirming"));
      M.api.post("/me/address-confirmation/confirm", { token }).then(done, (err) => status.fail("", { message: told(err, waiting, M.t("unconfirmed.not_confirmed"), "confirm") }));
    } else if (isLink()) M.route.go("/account/pending", { replace: true, quiet: true });
    return box;
  }

  M.unconfirmed = { LINK, isLink, takeToken, toSignIn, atLogin, carry, carryToEnrolment, keepForProvider, unstore, waiting, forget, said, banner, confirmView, enrolmentView, wayOut, deletedPage, pendingPart, deleteNow };
})(window.Maity);
