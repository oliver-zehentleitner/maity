// Two-factor sign-in on the account, /account/security (docs/api.md §2.8.1, §2.8.7): the
// state, the setup (password, QR and key, a code), the recovery codes once, new ones and
// turning it off. The same setup is the whole page of a session the hub holds in
// `enrolment_required` (§2.8.5), which reaches nothing else until it is done. Beside them on
// Security's Sign-in, the linked GitHub and GitLab accounts (§2.11.5).
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatTime } = M.dom;

  // The hub's refusals in words; anything else as it came.
  function said(err) {
    if (err.code === "code_invalid") return { message: M.t("security.code_wrong") };
    if (err.code === "secret_key_missing") return { message: M.t("security.unavailable") };
    if (err.code === "rate_limited") return { message: M.t("security.rate_limited") };
    if (err.details && err.details.reason === "second_factor_required") return { message: M.t("security.off_refused") };
    return err;
  }

  // Shown this once (§2.8.1): the page can leave them only by "I have saved them".
  function showCodes(box, codes, saved) {
    const words = codes.join("\n") + "\n";
    const leave = h("button", { type: "button", class: "primary", onclick: saved }, M.t("security.codes.saved"));
    append(clear(box), h("div", { class: "security-codes" },
      h("h4", { tabindex: "-1", class: "security-codes-title" }, M.t("security.codes.title")),
      h("p", { class: "hint" }, M.t("security.codes.hint")),
      h("ul", { class: "security-code-list" }, codes.map((c) => h("li", null, h("code", null, c)))),
      h("div", { class: "actions" },
        h("button", { type: "button", onclick: () => M.dom.saveFile("maity-recovery-codes.txt", words, "text/plain") }, M.t("security.codes.download")),
        leave)));
    window.setTimeout(() => leave.focus(), 0);
  }

  // The steps of the setup, drawn in box. finished() once the codes are saved; cancelled()
  // goes back. The secret stays in this function and is never kept anywhere else.
  function setup(box, finished, cancelled) {
    const ask = h("div", { hidden: true });
    const status = M.statusLine();
    const begin = h("button", { type: "button", class: "primary" }, M.t("security.setup"));
    begin.addEventListener("click", async () => {
      begin.disabled = true;
      status.busy(M.t("security.starting"));
      let started;
      try {
        started = await M.stepUp.run(() => M.api.post("/auth/second-factor/totp", {}), ask, M.t("security.setup.what"));
      } catch (err) {
        begin.disabled = false;
        if (err.code === "cancelled") status.done();
        else status.fail(M.t("security.not_done"), said(err));
        return;
      }
      status.done();
      confirmStep(box, started, finished, cancelled);
    });
    append(clear(box), begin, ask, status.el);
  }

  function confirmStep(box, started, finished, cancelled) {
    const status = M.statusLine();
    const input = h("input", { id: "security-code", autocomplete: "one-time-code", inputmode: "numeric", spellcheck: "false", required: true });
    const submit = h("button", { type: "submit", class: "primary" }, M.t("security.confirm"));
    const form = h("form", {
      class: "security-setup",
      onsubmit: async (e) => {
        e.preventDefault();
        const code = input.value.replace(/\s+/g, "");
        if (!code) { input.focus(); return; }
        submit.disabled = true;
        status.busy(M.t("security.confirming"));
        try {
          const answer = await M.api.post("/auth/second-factor/totp/confirm", { code });
          showCodes(box, answer.recovery_codes, finished);
        } catch (err) {
          submit.disabled = false;
          status.fail(M.t("security.not_done"), said(err));
          input.value = "";
          input.focus();
        }
      },
    },
    h("p", { class: "hint" }, M.t("security.scan")),
    h("div", { class: "qr-box" }, M.qr.svg(started.otpauth_uri, 200)),
    h("p", { class: "hint" }, M.t("security.key")),
    h("p", null, h("code", { class: "security-key" }, started.secret)),
    h("label", { for: "security-code" }, M.t("security.code")), input,
    h("div", { class: "actions" }, submit,
      cancelled ? h("button", { type: "button", onclick: cancelled }, M.t("security.cancel")) : null),
    status.el);
    append(clear(box), form);
    window.setTimeout(() => input.focus(), 0);
  }

  function stateWords(state) {
    if (!state.enrolled) return state.via === "email" ? M.t("security.state.mail") : M.t("security.state.off");
    const on = M.t("security.state.on", { since: formatTime(state.enrolled_at), left: state.recovery_codes_left });
    return state.last_used_at ? on + " " + M.t("security.state.last_used", { when: formatTime(state.last_used_at) }) : on;
  }

  // What the recovery codes need from the human (§2.8.1, tsk-zrq6xd39axpw): during the hub's
  // key rotation, codes it ends stop working with it; after it, or once all are used, there
  // are none that work. Either way, "New recovery codes" below is the answer.
  function codesWarning(state) {
    // With the factor off for the instance, new codes are refused (§2.8.5): nothing to ask for.
    if (!state.enrolled || state.instance_off) return null;
    if (state.recovery_codes_expiring > 0) return h("p", { class: "flag", role: "status" }, M.t("security.codes_expiring"));
    if (state.recovery_codes_left === 0) return h("p", { class: "flag", role: "status" }, M.t("security.codes_none"));
    return null;
  }

  // The account's section; it reads the state again after each change.
  async function section() {
    const heading = h("h3", { id: "security-heading", tabindex: "-1" }, M.t("security.title"));
    const body = h("div");
    const box = h("section", { class: "security", "aria-labelledby": "security-heading" }, heading,
      h("p", { class: "muted" }, M.t("security.hint")), body);

    async function draw(note) {
      let state;
      try {
        state = await M.api.get("/auth/second-factor");
      } catch (err) {
        append(clear(body), h("p", { class: err.code === "secret_key_missing" ? "muted" : "field-error", role: "status" }, said(err).message));
        return;
      }
      const ask = h("div", { hidden: true });
      const status = M.statusLine();
      const act = async (busy, call, what, after) => {
        status.busy(busy);
        let answer;
        try {
          answer = await M.stepUp.run(call, ask, what);
        } catch (err) {
          if (err.code === "cancelled") status.done();
          else status.fail(M.t("security.not_done"), said(err));
          return;
        }
        status.done();
        after(answer);
      };
      const steps = h("div");
      const redraw = (words) => () => draw(words);
      append(clear(body), h("p", { class: "security-state" }, stateWords(state)), codesWarning(state),
        note ? h("p", { class: "ok", role: "status" }, note) : null, steps);
      if (!state.enrolled) {
        setup(steps, redraw(M.t("security.done.on")), redraw(null));
        return;
      }
      append(steps, h("div", { class: "actions" },
        h("button", { type: "button", onclick: () => act(M.t("security.starting"), () => M.api.post("/auth/second-factor/recovery-codes", {}),
          M.t("security.new_codes.what"), (a) => showCodes(steps, a.recovery_codes, redraw(M.t("security.done.codes")))) }, M.t("security.new_codes")),
        state.required ? null : h("button", { type: "button", class: "danger", onclick: () => act(M.t("security.starting"), () => M.api.del("/auth/second-factor"),
          M.t("security.off.what"), redraw(M.t("security.done.off"))) }, M.t("security.off"))),
      ask, status.el);
    }
    await draw(null);
    return { el: box, heading };
  }

  // Linked accounts (§2.11.5), on Security's Sign-in (the owner's decision req-jtr733a4gr5p): the
  // GitHub and GitLab identities that sign in to this account, Link <provider> for each provider
  // the hub offers (GET /auth/methods, as the login page's buttons) that none of them is, and
  // Unlink. Both ask for the password and the second factor where the hub wants them
  // (M.stepUp). A link goes on at the provider, whose callback sends the browser back here
  // (/account/security) with nothing in the address: the list read then shows the new identity.
  function identityWords(err, provider) {
    const reason = err.details && err.details.reason;
    if (reason === "provider_linked") return { message: M.t("identities.refused.provider_linked", { provider }) };
    if (reason === "last_sign_in_method") return { message: M.t("identities.refused.last") };
    if (reason === "method_disabled" || (err.status === 404 && provider)) return { message: M.t("device.refused.disabled") };
    if (reason === "not_in_good_standing") return { message: M.t("identities.refused.standing") };
    if (err.code === "rate_limited") return { message: M.t("identities.refused.rate") };
    return err;
  }

  async function identities() {
    const heading = h("h3", { id: "identities-heading", tabindex: "-1" }, M.t("identities.title"));
    const body = h("div");
    const box = h("section", { class: "identities", "aria-labelledby": "identities-heading" }, heading,
      h("p", { class: "muted" }, M.t("identities.hint")), body);

    async function draw(note) {
      let items;
      let offered = [];
      try {
        // The providers are what the login page offers; without them, the list alone.
        const [list, methods] = await Promise.all([M.api.get("/me/identities"), M.api.get("/auth/methods").catch(() => null)]);
        items = Array.isArray(list && list.items) ? list.items : [];
        offered = (methods && Array.isArray(methods.providers) ? methods.providers : []).filter((p) => p && typeof p.id === "string" && p.id);
      } catch (err) {
        append(clear(body), h("p", { class: "send-status failed", role: "status" }, M.t("identities.read_failed", { reason: err.message })));
        return;
      }
      const ask = h("div", { class: "step-up-slot", hidden: true });
      const status = M.statusLine();
      const buttons = [];
      const busy = (on) => buttons.forEach((b) => { b.disabled = on; });
      // Unlink: the identity's own id; a 404 (unlinked meanwhile, elsewhere) is drawn as it now stands.
      async function unlink(item, label) {
        busy(true);
        status.busy(M.t("identities.unlinking"));
        try {
          await M.stepUp.run(() => M.api.del("/me/identities/" + encodeURIComponent(item.id)), ask, M.t("identities.unlink.what", { provider: label }));
        } catch (err) {
          busy(false);
          if (err.code === "cancelled") { status.done(); return; }
          if (err.status === 404) { draw(M.t("identities.gone", { provider: label })); return; }
          status.fail(M.t("identities.not_done"), identityWords(err, null));
          return;
        }
        draw(M.t("identities.unlinked", { provider: label, login: item.login || "" }));
      }
      // Link: the hub's flow bound to this session, then the provider's page, only by plain https.
      async function link(id, label) {
        busy(true);
        status.busy(M.t("identities.starting", { provider: label }));
        const path = "/me/identities/" + encodeURIComponent(id) + "/start";
        try {
          const answer = await M.stepUp.run(() => M.api.post(path, {}), ask, M.t("identities.link.what", { provider: label }));
          const url = M.dom.safeUrl(answer && answer.authorize_url);
          if (!url || !/^https:\/\//.test(url)) throw new M.api.ApiError(M.t("device.provider.bad_url"), 0, path, "bad_url");
          window.location.assign(url);
        } catch (err) {
          busy(false);
          if (err.code === "cancelled") { status.done(); return; }
          status.fail(M.t("identities.not_done"), identityWords(err, label));
        }
      }
      const rows = items.map((item) => {
        const label = M.sessions.providerLabel(item.provider);
        const button = h("button", { type: "button", class: "small", "aria-label": M.t("identities.unlink_label", { provider: label, login: item.login || "" }),
          onclick: () => unlink(item, label) }, M.t("identities.unlink"));
        buttons.push(button);
        const when = item.last_used_at ? M.t("identities.used", { linked: formatTime(item.linked_at), used: formatTime(item.last_used_at) })
          : M.t("identities.never_used", { linked: formatTime(item.linked_at) });
        return h("li", { class: "identity", "data-identity": item.id },
          h("p", null, h("strong", null, label), " ", h("span", { class: "identity-login" }, item.login || "")),
          h("p", { class: "muted" }, when), button);
      });
      const linked = new Set(items.map((x) => x.provider));
      const links = offered.filter((p) => !linked.has(p.id)).map((p) => {
        const label = M.sessions.providerLabel(p.id);
        const button = h("button", { type: "button", "data-provider": p.id, onclick: () => link(p.id, label) }, M.t("identities.link", { provider: label }));
        buttons.push(button);
        return button;
      });
      append(clear(body),
        note ? h("p", { class: "ok", role: "status" }, note) : null,
        rows.length ? h("ul", { class: "identity-list" }, rows) : h("p", { class: "muted" }, M.t("identities.none")),
        links.length ? h("div", { class: "actions" }, links) : null,
        ask, status.el);
    }
    await draw(null);
    return { el: box, heading };
  }

  // A session in `enrolment_required` (§2.8.5): the setup is its one page.
  function enrolPage(main, done, signOut) {
    document.title = M.t("security.enrol.title") + " · Maity";
    const steps = h("div");
    append(clear(main), h("section", { class: "door security-enrol" },
      h("h2", null, M.t("security.enrol.title")),
      h("p", null, M.t("security.enrol.lead")), steps,
      h("button", { type: "button", class: "link-button", onclick: signOut }, M.t("sf.sign_out"))));
    setup(steps, done, null);
  }

  M.security = { section, identities, enrolPage };
})(window.Maity);
