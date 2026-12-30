// Registration (docs/api.md §2.7.1): /register?next=…, signed out. The
// form asks for the address and a password; the hub answers the same for
// every address, and the account is made from the link it mails. Offered
// where the instance registers (GET /auth/methods), or where the
// invitation the person comes from admits them (§3.4). /register/provider
// is the sign-up of a GitHub or GitLab identity no account has (§2.11.3).
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear } = M.dom;
  const { PASSWORD_MIN } = M.dom;
  // What was entered so far: choosing the page's language draws the form again in it.
  // The passwords are not kept: the person types them again, nothing holds them outside the fields.
  let kept = { address: "", language: null };
  // "Register again" on the registration link's page (hub routes/register_page.py,
  // tsk-pxc5cx4hgb0y) hands the address over in a cookie sent only to /register, never in the
  // address: read once and removed at once, so a reload starts empty. Kept while this visit's
  // form stands, so a redraw of it (a language chosen) still has it; a visit that finds no form of
  // the last one on screen, and a sent form, start over, so a later /register in the same document
  // neither shows an old address nor misses a new handover.
  const AGAIN = "maity_register_again";
  let handed = null;
  let drawnBox = null;
  function handedOver() {
    if (handed !== null) return handed;
    handed = "";
    let found = "";
    try {
      const pair = document.cookie.split("; ").find((c) => c.startsWith(AGAIN + "="));
      if (!pair) return "";
      found = decodeURIComponent(pair.slice(AGAIN.length + 1).split(";")[0]);
      document.cookie = AGAIN + "=;max-age=0;path=/register;samesite=strict";
    } catch (e) { return ""; }
    handed = found;
    return found;
  }

  async function register(main, header, next) {
    if (M.route.current().path === "/register/provider") { await fromProvider(main, header); return; }
    if (!drawnBox || main.querySelector("article.register") !== drawnBox) handed = null;
    // Signed in, there is nothing to register: on to next, or the start.
    const session = await M.api.get("/auth/session").then(() => true, () => false);
    if (session) { M.route.go(next || "/all", { replace: true }); return; }
    M.authPages.bar(header);
    document.title = M.t("register.title") + " · Maity";
    const box = h("article", { class: "register" });
    drawnBox = box;
    // The legal pages that are set, under the form (§16.7.1), until the frame's footer names them.
    const legal = M.legal.links();
    // The panel beside the form: the art alone until the pitch is asked for (below).
    const page = M.authPages.door(null, [box, legal]);
    const panel = (next) => { page.replaceChild(next, page.firstChild); };
    append(clear(main), page);
    M.siteChrome.enter("/register", () => { legal.remove(); });
    const signIn = next ? "/login?next=" + encodeURIComponent(next) : "/login";
    // Where the visitor came from (§16.7.2): the landing page's link carries
    // ?v=<variant>&c=<code>; sent as origin, the hub keeps only what it knows.
    const query = M.route.current().query;
    const v = query.get("v"), c = query.get("c");
    const origin = {};
    // The patterns are the landing editor's (js/landing.js), read here when the page is drawn.
    if (v && (v === "default" || M.landing.SLUG.test(v))) origin.variant = v;
    if (c && M.landing.CODE.test(c)) origin.campaign = c;
    // May this person register here? The instance's mode (§2.6.1), or an
    // address-bound invitation that admits (§3.4) when they come from one.
    let methods = null;
    let invitation = null;
    try {
      methods = await M.api.get("/auth/methods");
      // Only a token of the hub's form (§3.4) is asked about.
      const invited = next && /^\/invite\/([A-Za-z0-9_-]{22})$/.exec(next);
      if (invited) invitation = await M.api.get("/invitations/" + encodeURIComponent(invited[1])).catch(() => null);
    } catch (err) {
      append(box, h("p", { class: "send-status failed" }, M.t("register.read_failed", { reason: err.message })));
      return;
    }
    const allowed = (methods && methods.registration) || (invitation && invitation.registration === "sign_in_or_register");
    const heading = M.t("register.title");
    if (allowed) {
      const pitch = M.authPages.pitch("sign_up", heading);
      panel(pitch.panel);
      append(box, pitch.title);
    } else append(box, h("h1", null, heading));
    if (!allowed) {
      append(box, h("p", null, M.t("register.closed")),
        h("p", null, M.tn("register.closed_sign_in", { link: h("a", { href: signIn }, M.t("register.closed_sign_in.link")) })));
      return;
    }
    const address = h("input", { id: "register-address", type: "email", autocomplete: "email", required: true });
    address.value = kept.address || handedOver();
    // The two languages of §6.2: this page's, and the one agents write in, which starts as the
    // first of the browser's the hub offers.
    // The agents' language stays what the person made it, whatever the page's becomes.
    // Not chosen yet, it starts at the page's, in case the list of languages cannot be had.
    let pickedLanguage = !!kept.language;
    const picker = M.languagePicker("register-language", kept.language || M.i18n.language);
    kept = { address: "", language: null };
    picker.select.addEventListener("change", () => { pickedLanguage = true; });
    const site = M.interfacePicker("register-interface", M.i18n.language, false);
    if (site) site.addEventListener("change", async () => {
      kept = { address: address.value, language: pickedLanguage ? picker.select.value : null };
      await M.i18n.choose(site.value);
      M.redraw();
    });
    M.languages().then((items) => {
      if (!items || pickedLanguage) return;
      const found = M.i18n.fromBrowser(items.filter((l) => l.common).map((l) => l.tag));
      if (found) picker.set(found);
    });
    const password = h("input", { id: "register-password", type: "password", autocomplete: "new-password", required: true, minlength: String(PASSWORD_MIN) });
    const repeat = h("input", { id: "register-repeat", type: "password", autocomplete: "new-password", required: true });
    const status = M.statusLine();
    const submit = h("button", { type: "submit", class: "btn btn-primary" }, M.t("register.submit"));
    const form = h("form", {
      class: "register-form",
      novalidate: true,
      onsubmit: async (e) => {
        e.preventDefault();
        if (!address.value.trim()) { status.fail(M.t("register.not_sent"), { message: M.t("register.need_address") }); address.focus(); return; }
        if ([...password.value].length < PASSWORD_MIN) { status.fail(M.t("register.not_sent"), { message: M.t("register.short_password", { min: PASSWORD_MIN }) }); password.focus(); return; }
        if (password.value !== repeat.value) { status.fail(M.t("register.not_sent"), { message: M.t("register.passwords_differ") }); repeat.focus(); return; }
        submit.disabled = true;
        status.busy(M.t("register.sending"));
        // Only a choice of the person's goes on the account (§6.2): without one it follows the browser.
        const chosenSite = M.i18n.explicit();
        let answer;
        try {
          answer = await M.api.post("/auth/register", Object.assign({ address: address.value.trim(), password: password.value, language: picker.select.value }, chosenSite ? { interface_language: chosenSite } : {}, next ? { next } : {},
            Object.keys(origin).length ? { origin } : {}));
        } catch (err) {
          submit.disabled = false;
          status.fail(M.t("register.not_sent"), registerWords(err));
          return;
        }
        handed = null;  // sent: a later visit starts empty unless a new address is handed over
        // The same answer for every address (§2.7.1): what comes next is in the mail.
        const hours = Math.round(((answer && answer.expires_in) || 86400) / 3600);
        clear(box);
        // The pitch is said; the panel shows the art alone, and the mail's icon heads the answer.
        panel(M.authPages.door(null, []).firstChild);
        const done = h("h2", { tabindex: "-1" }, M.t("register.check_mail"));
        append(box, h("span", { class: "sent-icon", "aria-hidden": "true" }), done,
          h("p", null, M.t("register.link_sent", { address: address.value.trim(), count: hours })),
          h("p", null, next ? M.t("register.follow_back") : M.t("register.follow")),
          h("p", { class: "muted" }, M.t("register.no_mail")));
        window.setTimeout(() => done.focus(), 0);
      },
    },
    invitation && invitation.address_bound ? h("p", { class: "hint" }, M.t("register.invited_address")) : null,
    h("label", { for: "register-address" }, M.t("register.address")), address,
    h("label", { for: "register-password" }, M.t("register.password", { min: PASSWORD_MIN })), password,
    h("label", { for: "register-repeat" }, M.t("register.repeat")), repeat,
    site ? h("label", { for: "register-interface" }, M.t("language.interface.label")) : null, site,
    h("label", { for: "register-language" }, M.t("register.language.label")), picker.search, picker.select,
    h("p", { class: "hint" }, M.t("register.language.hint")),
    submit, status.el,
    h("p", { class: "muted alt" }, M.tn("register.have_account", { link: h("a", { href: signIn }, M.t("register.have_account.link")) })));
    // The instance's terms (§2.7.2, from GET /auth/methods): accepted on the
    // link's page, where their version is signed; named here so nobody is
    // surprised there. A link only when it is plain https.
    const terms = methods && methods.terms;
    const termsUrl = terms && M.dom.safeUrl(terms.url);
    const termsWord = () => (termsUrl ? h("a", { href: termsUrl, target: "_blank", rel: "noopener noreferrer" }, M.t("register.terms.word")) : M.t("register.terms.word"));
    append(box, h("p", { class: "muted" }, M.t("register.explain")),
      terms ? h("p", { class: "hint register-terms" }, terms.version
        ? M.tn("register.terms_version", { terms: termsWord(), version: terms.version })
        : M.tn("register.terms", { terms: termsWord() })) : null,
      form);
  }

  function registerWords(err) {
    const d = err.details || {};
    if (d.reason === "registration_closed") return { message: M.t("register.refused.closed") };
    // Per source an hour, the instance's breaker a minute (§2.7.3): no promise of either.
    if (err.code === "rate_limited") return { message: M.t("register.refused.rate_limited") };
    const refused = M.fieldRefusal(err, { anyCode: true });
    return refused ? { message: refused.message } : err;
  }

  // /register/provider (§2.11.3): where the hub's callback sends a GitHub or GitLab identity no
  // account has. The draft it stored is bound to this browser by a cookie the page never sees
  // (maity_signup) and lives 10 minutes: GET /auth/oauth/signup reads it, POST uses it once. The
  // provider is named by the one label map (M.sessions.providerLabel), not the hub's label.
  async function fromProvider(main, header) {
    const session = await M.api.get("/auth/session").then(() => true, () => false);
    if (session) { M.route.go("/all", { replace: true }); return; }
    M.authPages.bar(header);
    document.title = M.t("register.provider.page_title") + " · Maity";
    const box = h("article", { class: "register register-provider" });
    const legal = M.legal.links();
    const page = M.authPages.door(null, [box, legal]);
    append(clear(main), page);
    M.siteChrome.enter("/register", () => { legal.remove(); });
    const toLogin = () => h("a", { href: "/login" }, M.t("register.provider.start_again"));
    // A draft that is gone (expired, used, voided by a new start or a provider switched off) is
    // one answer, 404, here and on the POST.
    const gone = () => append(clear(box), h("h1", null, M.t("register.provider.page_title")),
      h("p", { class: "flag", role: "status" }, M.t("register.provider.gone")),
      h("p", null, M.tn("register.provider.gone_next", { login: toLogin(), register: h("a", { href: "/register" }, M.t("register.provider.with_address")) })));
    let draft;
    try {
      draft = await M.api.get("/auth/oauth/signup");
    } catch (err) {
      if (err.status === 404) { gone(); return; }
      append(box, h("h1", null, M.t("register.provider.page_title")),
        h("p", { class: "send-status failed" }, M.t("register.provider.read_failed", { reason: providerWords(err).message })));
      return;
    }
    const provider = M.sessions.providerLabel(draft.provider);
    const field = (id, label, input, hint) => {
      const error = h("p", { class: "field-error", id: id + "-error", role: "alert" });
      input.setAttribute("aria-describedby", (hint ? id + "-hint " : "") + id + "-error");
      return { input, error, nodes: [h("label", { for: id }, label), input, hint ? h("p", { class: "hint", id: id + "-hint" }, hint) : null, error] };
    };
    const address = h("input", { id: "provider-address", type: "email", readonly: true });
    address.value = draft.address || "";
    const handle = field("provider-handle", M.t("register.provider.handle"),
      h("input", { id: "provider-handle", autocomplete: "username", spellcheck: "false", autocapitalize: "none", required: true }), M.t("register.provider.handle_hint"));
    handle.input.value = draft.handle_suggestion || "";
    const name = field("provider-name", M.t("register.provider.display_name"),
      h("input", { id: "provider-name", autocomplete: "name", required: true }), M.t("register.provider.display_name_hint"));
    const password = field("provider-password", M.t("register.password", { min: PASSWORD_MIN }),
      h("input", { id: "provider-password", type: "password", autocomplete: "new-password", required: true, minlength: String(PASSWORD_MIN) }), M.t("register.provider.password_hint"));
    const repeat = field("provider-repeat", M.t("register.repeat"), h("input", { id: "provider-repeat", type: "password", autocomplete: "new-password", required: true }));
    // The terms (§2.7.2), with the version the GET named: it is the one sent, so terms changed
    // meanwhile are the POST's field error. A link only when plain https.
    const terms = draft.terms && draft.terms.version ? draft.terms : null;
    const termsUrl = terms && M.dom.safeUrl(terms.url);
    const termsBox = terms ? h("input", { id: "provider-terms", type: "checkbox", required: true }) : null;
    const termsPart = terms ? field("provider-terms", null, termsBox) : null;
    const all = [handle, name, password, repeat].concat(termsPart ? [termsPart] : []);
    const show = (errors) => {
      all.forEach((f) => { f.error.textContent = ""; f.input.removeAttribute("aria-invalid"); });
      errors.forEach(([f, words]) => { f.error.textContent = words; f.input.setAttribute("aria-invalid", "true"); });
      if (errors.length) errors[0][0].input.focus();
    };
    const status = M.statusLine();
    const submit = h("button", { type: "submit", class: "btn btn-primary" }, M.t("register.provider.submit"));
    const form = h("form", {
      class: "register-form",
      novalidate: true,
      onsubmit: async (e) => {
        e.preventDefault();
        const errors = [];
        if (!handle.input.value.trim()) errors.push([handle, M.t("register.provider.need_handle")]);
        if (!name.input.value.trim()) errors.push([name, M.t("register.provider.need_name")]);
        if ([...password.input.value].length < PASSWORD_MIN) errors.push([password, M.t("register.short_password", { min: PASSWORD_MIN })]);
        else if (password.input.value !== repeat.input.value) errors.push([repeat, M.t("register.passwords_differ")]);
        if (termsBox && !termsBox.checked) errors.push([termsPart, M.t("register.provider.terms_required")]);
        show(errors);
        if (errors.length) { status.done(); return; }
        submit.disabled = true;
        status.busy(M.t("register.provider.sending"));
        const chosenSite = M.i18n.explicit();
        let answer;
        try {
          answer = await M.api.post("/auth/oauth/signup", Object.assign({ handle: handle.input.value.trim(), display_name: name.input.value.trim(),
            password: password.input.value }, terms ? { terms_version: terms.version } : {}, chosenSite ? { interface_language: chosenSite } : {}));
        } catch (err) {
          submit.disabled = false;
          if (err.status === 404) { gone(); return; }
          const at = { handle, display_name: name, password, terms_version: termsPart };
          const fields = M.dom.invalidFields(err);
          const said = fields ? Object.entries(fields).filter(([k]) => at[k]).map(([k, reason]) => [at[k], fieldWords(k, reason)]) : [];
          if (said.length) { show(said); status.done(); return; }
          if (err.status === 409 && err.details && err.details.reason === "address_has_account") {
            append(clear(box), h("h1", null, M.t("register.provider.page_title")),
              h("p", { class: "flag", role: "status" }, M.t("register.provider.has_account", { provider })),
              h("p", null, h("a", { href: "/login" }, M.t("register.have_account.link"))));
            return;
          }
          status.fail(M.t("register.provider.not_made"), providerWords(err));
          return;
        }
        // Under `open` the account is made at once (§2.11.3), unconfirmed (§2.11.4): 200 and the
        // session set. Signed in, on to the answer's next, where the banner asks to confirm the
        // address. Under `second_factor: email` a second-factor session instead, whose mail went to
        // the unconfirmed address: its step's own address, as after a sign-in link (§2.8.2), and
        // the next kept on the session.
        if (answer && answer.second_factor) {
          M.route.go("/sign-in/second-factor", { replace: true });
          return;
        }
        if (answer && answer.member) {
          M.route.go(M.safeNext(answer.next) || "/", { replace: true });
          return;
        }
        // Otherwise 202, the same for every address (allowlist, closed, a blocked address).
        const hours = Math.round(((answer && answer.expires_in) || 86400) / 3600);
        clear(box);
        const done = h("h2", { tabindex: "-1" }, M.t("register.check_mail"));
        append(box, h("span", { class: "sent-icon", "aria-hidden": "true" }), done,
          h("p", null, M.t("register.link_sent", { address: draft.address, count: hours })),
          h("p", null, M.t("register.provider.follow")),
          h("p", { class: "muted" }, M.t("register.provider.no_mail")));
        window.setTimeout(() => done.focus(), 0);
      },
    },
    h("label", { for: "provider-address" }, M.t("register.address")), address,
    h("p", { class: "hint" }, M.t("register.provider.address_hint")),
    handle.nodes, name.nodes, password.nodes, repeat.nodes,
    termsPart ? h("label", { class: "check", for: "provider-terms" }, termsBox, " ",
      M.tn("register.provider.terms", { terms: termsUrl ? h("a", { href: termsUrl, target: "_blank", rel: "noopener noreferrer" }, M.t("register.terms.word")) : M.t("register.terms.word"), version: terms.version })) : null,
    termsPart ? termsPart.error : null,
    submit, status.el);
    append(box, h("h1", null, M.t("register.provider.title", { provider })),
      h("p", null, M.t("register.provider.intro", { provider, login: draft.login || "" })),
      form,
      h("p", { class: "muted alt" }, M.tn("register.have_account", { link: h("a", { href: "/login" }, M.t("register.have_account.link")) })));
  }

  // A field the POST refused (§2.11.3, as §2.7.1's completion): the handle's syntax, a reserved
  // or (under `open`) a taken one, the display name, a short password, the terms.
  function fieldWords(field, reason) {
    if (field === "handle") {
      if (reason === "reserved") return M.t("register.provider.handle_reserved");
      if (reason === "taken") return M.t("register.provider.handle_taken");
      return M.t("register.provider.handle_invalid");
    }
    if (field === "display_name") return M.t("register.provider.display_name_invalid");
    if (field === "password") return M.t("register.short_password", { min: PASSWORD_MIN });
    if (field === "terms_version") return reason === "changed" ? M.t("register.provider.terms_changed") : M.t("register.provider.terms_required");
    return String(reason);
  }

  // The hub's other answers: a rate limit (§2.11.7; new accounts per hour under `open`), as
  // §2.7.3's are said; anything else as it came (a maintenance window among them).
  function providerWords(err) {
    if (err.code === "rate_limited") {
      return { message: err.details && err.details.reason === "new_accounts_per_hour" ? M.t("register.provider.later") : M.t("register.refused.rate_limited") };
    }
    return err;
  }

  M.register = { page: register };
})(window.Maity);
