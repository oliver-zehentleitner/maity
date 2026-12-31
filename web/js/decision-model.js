// The decision model of the owner (docs/api.md §11.9) on the account's Security
// (/account/security/decision-model): the model that checks, for the owner's own agents, the
// messages of an agent chat under an allow entry with `incoming: "screened"` (§9.6, §9.8). Built
// like Forge access (js/forge.js): the key a write-only field, never shown again, nor the
// endpoint. Storing one asks for the password or a code (§2.8.4), as does a change that lets more
// through unread (a lower threshold, a higher daily limit); the hub decides which change does, so
// both go through the question. A removal asks for nothing. The page offers both providers: the
// hub's answer does not say which ones this instance takes, so one it does not take is said from
// the hub's `disabled`.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatTime } = M.dom;

  const STATUS = {
    active: () => M.t("dm.status.active"), rejected: () => M.t("dm.status.rejected"),
    disabled: () => M.t("dm.status.disabled"), unreadable: () => M.t("dm.status.unreadable"),
  };
  // What a stored model that is not working means for the messages, by its status.
  const NOT_WORKING = {
    rejected: () => M.t("dm.not_working.rejected"), disabled: () => M.t("dm.not_working.disabled"),
    unreadable: () => M.t("dm.not_working.unreadable"),
  };
  // The reason codes of `last_failure`; the first four are also the test call's `details.why`.
  const FAILURE = {
    unreachable: () => M.t("dm.failure.unreachable"), refused: () => M.t("dm.failure.refused"),
    status: () => M.t("dm.failure.status"), malformed: () => M.t("dm.failure.malformed"),
    unreadable: () => M.t("dm.failure.unreadable"),
  };
  const WHY = ["unreachable", "refused", "status", "malformed"];
  // The codes of details.fields this page has words for, per field; any other is said plainly.
  const FIELD = {
    endpoint: { required: () => M.t("dm.field.endpoint.required"), not_an_endpoint: () => M.t("dm.field.endpoint.not_an_endpoint") },
    key: { required: () => M.t("dm.field.key.required"), format: () => M.t("dm.field.key.format") },
    model: { not_listed: () => M.t("dm.field.model.not_listed"), format: () => M.t("dm.field.model.format"), required: () => M.t("dm.field.model.required"),
      control_character: () => M.t("dm.field.model.format") },
    threshold: { format: () => M.t("dm.field.threshold.format"), out_of_range: () => M.t("dm.field.threshold.out_of_range"),
      not_for_form: () => M.t("dm.field.threshold.not_for_form") },
    daily_limit: { out_of_range: () => M.t("dm.field.daily_limit.out_of_range") },
    consent: { required: () => M.t("dm.field.consent.required") },
  };
  const word = (map, code, other) => (Object.hasOwn(map, code) ? map[code]() : other);
  const DAILY_DEFAULT = 500;

  // A refusal that is no field's, in words; `patch` for the change of threshold and daily limit.
  function said(err, patch) {
    const d = err.details || {};
    const fields = M.dom.invalidFields(err);
    if (fields && fields.provider === "disabled") return { message: M.t("dm.refused.disabled") };
    if (err.code === "invalid" && d.reason === "model_unreachable") {
      return { message: M.t("dm.refused.unreachable", { why: WHY.includes(d.why) ? FAILURE[d.why]() : M.t("dm.failure.other") }) };
    }
    if (err.code === "secret_key_missing") return { message: M.t("dm.refused.no_key") };
    if (err.code === "rate_limited") return { message: patch ? M.t("dm.refused.rate_patch") : M.t("dm.refused.rate_put") };
    if (err.code === "forbidden" && d.reason === "address_unconfirmed") return { message: M.t("dm.refused.address_unconfirmed") };
    return err;
  }

  // A form field (M.dom.field) in a box of its own, which the page hides with the provider:
  // { input, error, el, clear }.
  function field(id, label, input, hint) {
    const f = M.dom.field(id, label, input, hint);
    f.el = h("div", { class: "field" }, f.nodes);
    return f;
  }
  // Says `text` at field f and marks it; the caller focuses the first one.
  const say = (f, text) => { f.error.textContent = text; f.input.setAttribute("aria-invalid", "true"); };
  // The refusals of the fields, each said at its field, the first one focused; false when none was.
  function atFields(err, at) {
    const fields = M.dom.invalidFields(err) || {};
    let first = null;
    for (const [name, code] of Object.entries(fields)) {
      const f = Object.hasOwn(at, name) ? at[name] : null;
      if (!f || f.el.hidden) continue;
      say(f, Object.hasOwn(FIELD, name) ? word(FIELD[name], code, M.t("dm.field.invalid")) : M.t("dm.field.invalid"));
      first = first || f.input;
    }
    if (first) first.focus();
    return !!first;
  }
  function clearFields(at) {
    for (const f of Object.values(at)) f.clear();
  }
  // A number field's value: null when empty, else the number, or the text as typed when it is no
  // finite number, so the hub says format. NaN or Infinity would go out as JSON null, which for the
  // threshold means the instance's own and would be stored without a word.
  const numberOf = (input) => {
    const text = input.value.trim();
    if (text === "") return null;
    const n = Number(text);
    return Number.isFinite(n) ? n : text;
  };
  // A browser keeps what it cannot read as a number out of the field's value, which then reads
  // empty (validity.badInput): sent, it would mean "none". Each such field is said here, by the
  // words the hub would use, and nothing is sent; true when one was.
  const NOT_A_NUMBER = { threshold: () => M.t("dm.field.threshold.format"), daily_limit: () => M.t("dm.field.daily_limit.out_of_range") };
  function unreadNumbers(at) {
    let first = null;
    for (const name of Object.keys(NOT_A_NUMBER)) {
      const f = at[name];
      if (!f || f.el.hidden || !(f.input.validity && f.input.validity.badInput)) continue;
      say(f, NOT_A_NUMBER[name]());
      first = first || f.input;
    }
    if (first) first.focus();
    return !!first;
  }
  const numberInput = (step, min, max, mode) => h("input", { type: "number", step, min, max, inputmode: mode });

  function facts(dm) {
    const what = dm.provider === "openrouter" ? M.t("dm.state.router", { name: dm.name || dm.model }) : M.t("dm.state.custom", { model: dm.model });
    const form = dm.form === "decisions" ? M.t("dm.form.decisions") : dm.form === "chat" ? M.t("dm.form.chat") : M.t("dm.form.unknown");
    const last = dm.last_failure;
    return h("dl", { class: "facts dm-state" },
      h("dt", null, M.t("dm.state.model")), h("dd", null, what),
      h("dt", null, M.t("dm.state.form")), h("dd", null, form),
      dm.form === "decisions" ? [h("dt", null, M.t("dm.state.threshold")),
        h("dd", null, dm.threshold_set ? M.t("dm.threshold.own", { value: String(dm.threshold) }) : M.t("dm.threshold.instance", { value: String(dm.threshold) }))] : null,
      h("dt", null, M.t("dm.state.status")), h("dd", { class: "dm-status" }, word(STATUS, dm.status, String(dm.status || ""))),
      // The count moves with the hub's screening worker (D3, tsk-kd8fstfe32fk); the test call is not counted.
      h("dt", null, M.t("dm.state.checks")),
      h("dd", { class: "dm-checks" }, M.t("dm.checks", { used: String(dm.checks ? dm.checks.used : 0), limit: String(dm.daily_limit) })),
      h("dt", null, M.t("dm.state.last_failure")), h("dd", { class: "dm-last-failure" }, last
        ? M.t("dm.failure.at", { reason: word(FAILURE, last.reason, M.t("dm.failure.other")), when: formatTime(last.at) }) : M.t("dm.failure.none")),
      h("dt", null, M.t("dm.state.set")), h("dd", null, formatTime(dm.set_at)),
      h("dt", null, M.t("dm.state.checked")), h("dd", null, dm.checked_at ? formatTime(dm.checked_at) : M.t("dm.checked.none")));
  }

  async function section(ctx) {
    if (ctx.me.kind !== "human") return null;
    const heading = h("h3", { id: "dm-heading", tabindex: "-1" }, M.t("dm.title"));
    const ask = h("div", { class: "step-up-slot" });
    ask.hidden = true;
    const status = M.statusLine();
    const body = h("div");
    const box = h("section", { class: "decision-model", "aria-labelledby": "dm-heading" },
      heading, h("p", { class: "muted" }, M.t("dm.intro")), status.el, ask, body);
    let done = null;

    // Threshold and daily limit of the stored model (PATCH); only what changed is sent.
    function changeForm(dm) {
      const decisions = dm.form === "decisions";
      const at = {
        threshold: field("dm-threshold", M.t("dm.threshold.label"), numberInput("0.01", "0.5", "1", "decimal"), M.t("dm.threshold.hint")),
        daily_limit: field("dm-limit", M.t("dm.limit.label"), numberInput("1", "1", "10000", "numeric")),
      };
      at.threshold.input.value = dm.threshold_set ? String(dm.threshold) : "";
      at.daily_limit.input.value = String(dm.daily_limit);
      at.threshold.el.hidden = !decisions;
      // The chat form reads no threshold: there the form is the daily limit alone, and says so.
      const busy = decisions ? M.t("dm.change.busy") : M.t("dm.change.busy_limit");
      const save = h("button", { type: "submit" }, M.t("dm.change.save"));
      // novalidate: the browser's own checks would refuse a threshold of 0.955 (step) and speak
      // over the field errors below.
      return h("form", { class: "inline-form dm-change", novalidate: true, onsubmit: async (e) => {
        e.preventDefault();
        clearFields(at);
        if (unreadNumbers(at)) return;
        const change = {};
        const threshold = numberOf(at.threshold.input);
        if (decisions && threshold !== (dm.threshold_set ? dm.threshold : null)) change.threshold = threshold;
        const limit = numberOf(at.daily_limit.input);
        if (limit !== dm.daily_limit) change.daily_limit = limit;
        if (!Object.keys(change).length) { done = decisions ? M.t("dm.change.same") : M.t("dm.change.same_limit"); await load(); return; }
        save.disabled = true;
        status.busy(busy + "…");
        try {
          await M.stepUp.run(() => M.api.patch("/me/decision-model", change), ask, M.t("dm.change.what"));
        } catch (err) {
          save.disabled = false;
          if (err.code === "cancelled" || atFields(err, at)) { status.done(); return; }
          status.fail((reason) => M.t("forge.failed", { what: busy, reason }), said(err, true));
          return;
        }
        done = M.t("dm.change.done");
        await load();
      } }, h("h4", null, decisions ? M.t("dm.change.title") : M.t("dm.change.title_limit")), at.threshold.el, at.daily_limit.el, h("div", { class: "actions" }, save));
    }

    // Storing a model (PUT): the hub makes one test call before it stores anything.
    function storeForm(dm) {
      const router = h("input", { type: "radio", name: "dm-provider", id: "dm-provider-router", value: "openrouter" });
      const custom = h("input", { type: "radio", name: "dm-provider", id: "dm-provider-custom", value: "custom" });
      const ofCustom = dm.configured && dm.provider === "custom";
      router.checked = !ofCustom;
      custom.checked = ofCustom;
      const models = h("select", null, dm.available.map((e) => h("option", { value: e.id }, e.name)));
      if (dm.configured && !ofCustom && dm.available.some((e) => e.id === dm.model)) models.value = dm.model;
      const formSelect = h("select", null, h("option", { value: "decisions" }, M.t("dm.form.decisions")), h("option", { value: "chat" }, M.t("dm.form.chat")));
      // The decisions form unless one chooses chat (§11.9 `form`), and the stored form when replacing one's own.
      formSelect.value = ofCustom && dm.form === "chat" ? "chat" : "decisions";
      // new-password: a password manager would otherwise offer to keep the key as this site's password.
      const key = h("input", { type: "password", autocomplete: "new-password", spellcheck: "false" });
      const at = {
        model: field("dm-model", M.t("dm.model.label"), models),
        endpoint: field("dm-endpoint", M.t("dm.endpoint.label"), h("input", { type: "url", spellcheck: "false", autocomplete: "off" }), M.t("dm.endpoint.hint")),
        custom_model: field("dm-custom-model", M.t("dm.custom_model.label"), h("input", { type: "text", spellcheck: "false", autocomplete: "off", maxlength: "200" })),
        form: field("dm-form", M.t("dm.form.label"), formSelect),
        key: field("dm-key", M.t("dm.key.label"), key, M.t("dm.key.hint")),
        threshold: field("dm-new-threshold", M.t("dm.threshold.label"), numberInput("0.01", "0.5", "1", "decimal"), M.t("dm.threshold.hint")),
        daily_limit: field("dm-new-limit", M.t("dm.limit.label"), numberInput("1", "1", "10000", "numeric")),
      };
      at.daily_limit.input.value = String(dm.configured ? dm.daily_limit : DAILY_DEFAULT);
      // A replacement starts from the owner's own threshold: a PUT without one would drop it to the
      // instance's (§11.9), so a new key alone must not loosen what was set.
      if (dm.configured && dm.threshold_set && dm.threshold !== null) at.threshold.input.value = String(dm.threshold);
      // The notice the owner confirms (`consent`, §11.9 "What leaves the instance"), by provider.
      const noticeRouter = h("p", { class: "dm-notice-router" }, M.t("dm.notice.router"));
      const noticeCustom = h("p", { class: "dm-notice-custom" }, M.t("dm.notice.custom"));
      const notice = h("div", { class: "dm-notice", id: "dm-notice" }, h("h5", null, M.t("dm.notice.title")), noticeRouter, noticeCustom);
      const consent = h("input", { type: "checkbox", id: "dm-consent" });
      const consentError = h("p", { class: "field-error", id: "dm-consent-error", role: "alert" });
      consent.setAttribute("aria-describedby", "dm-notice dm-consent-error");
      const consentRow = h("div", { class: "choice" }, consent, h("label", { for: "dm-consent" }, M.t("dm.consent")));
      at.consent = { input: consent, error: consentError, el: consentRow,
        clear: () => { consentError.textContent = ""; consent.removeAttribute("aria-invalid"); } };
      const keyLabel = at.key.el.querySelector("label");
      const shown = () => {
        const own = custom.checked;
        at.model.el.hidden = own;
        at.endpoint.el.hidden = !own;
        at.custom_model.el.hidden = !own;
        at.form.el.hidden = !own;
        // With the router the form is the list entry's; with one's own endpoint the chat form reads no threshold.
        at.threshold.el.hidden = own && formSelect.value === "chat";
        noticeRouter.hidden = own;
        noticeCustom.hidden = !own;
        keyLabel.textContent = own ? M.t("dm.key.label_optional") : M.t("dm.key.label");
      };
      for (const el of [router, custom, formSelect]) el.addEventListener("change", shown);
      // A key is for one provider: one typed for the router never goes to one's own endpoint, nor
      // back. The consent is for the notice shown, which changes with the provider, so it is given
      // again; the field errors were the other provider's.
      for (const el of [router, custom]) el.addEventListener("change", () => { key.value = ""; consent.checked = false; clearFields(at); });
      shown();
      const save = h("button", { type: "submit", class: "primary" }, M.t("dm.store.save"));
      // novalidate, as on the change form: the endpoint's and the numbers' errors are the hub's words here.
      return h("form", { class: "inline-form dm-store", novalidate: true, onsubmit: async (e) => {
        e.preventDefault();
        clearFields(at);
        if (unreadNumbers(at)) return;
        const own = custom.checked;
        // An empty field is left out, so the hub says what is missing (`required`) rather than judging "".
        const put = own ? { provider: "custom", form: formSelect.value } : { provider: "openrouter", model: models.value };
        if (own && at.endpoint.input.value.trim()) put.endpoint = at.endpoint.input.value.trim();
        if (own && at.custom_model.input.value.trim()) put.model = at.custom_model.input.value.trim();
        if (key.value) put.key = key.value;
        const threshold = numberOf(at.threshold.input);
        if (threshold !== null && !at.threshold.el.hidden) put.threshold = threshold;
        const limit = numberOf(at.daily_limit.input);
        if (limit !== null) put.daily_limit = limit;
        put.consent = consent.checked;
        save.disabled = true;
        status.busy(M.t("dm.store.busy") + "…");
        try {
          await M.stepUp.run(() => M.api.put("/me/decision-model", put), ask, M.t("dm.store.what"));
        } catch (err) {
          save.disabled = false;
          // The model's name at one's own endpoint is `model` in the body, at its own field here.
          const atNow = own ? Object.assign({}, at, { model: at.custom_model }) : at;
          if (err.code === "cancelled" || atFields(err, atNow)) { status.done(); return; }
          // A refusal of no field leaves nothing to correct here: the key is typed again, not kept.
          key.value = "";
          status.fail((reason) => M.t("forge.failed", { what: M.t("dm.store.busy"), reason }), said(err, false));
          return;
        }
        key.value = "";
        done = M.t("dm.store.done");
        await load();
      } },
      h("h4", null, dm.configured ? M.t("dm.store.title.replace") : M.t("dm.store.title.new")),
      h("fieldset", { class: "dm-provider" }, h("legend", null, M.t("dm.provider.label")),
        h("div", { class: "choice" }, router, h("label", { for: "dm-provider-router" }, M.t("dm.provider.router"))),
        h("div", { class: "choice" }, custom, h("label", { for: "dm-provider-custom" }, M.t("dm.provider.custom")))),
      at.model.el, at.endpoint.el, at.custom_model.el, at.form.el, at.key.el, at.threshold.el, at.daily_limit.el,
      notice, consentRow, consentError, h("div", { class: "actions" }, save));
    }

    async function load() {
      // Every redraw ends a question still open for the forms it replaces, so no call they started
      // can be confirmed after them.
      M.stepUp.cancel(ask);
      let dm;
      try {
        dm = await M.api.get("/me/decision-model");
      } catch (err) {
        status.fail(M.t("dm.unread"), err);
        return;
      }
      status.done();
      const remove = dm.configured ? h("button", { type: "button", class: "dm-remove", onclick: async () => {
        // A store or change still asking for the factor ends first, as its own Cancel would: once
        // the model is removed, confirming it would store it again.
        M.stepUp.cancel(ask);
        remove.disabled = true;
        status.busy(M.t("dm.remove.busy") + "…");
        try {
          await M.api.del("/me/decision-model");
        } catch (err) {
          remove.disabled = false;
          status.fail((reason) => M.t("forge.failed", { what: M.t("dm.remove.busy"), reason }), err);
          return;
        }
        done = M.t("dm.remove.done");
        await load();
      } }, M.t("dm.remove.button")) : null;
      // An instance that takes none lists no model: what is stored is still shown and removable.
      const off = !dm.available.length;
      const shownDone = done;
      done = null;
      append(clear(body),
        shownDone !== null ? h("p", { class: "ok", role: "status" }, shownDone) : null,
        dm.configured ? [facts(dm), Object.hasOwn(NOT_WORKING, dm.status) ? h("p", { class: "flag dm-not-working", role: "status" }, NOT_WORKING[dm.status]()) : null,
          h("div", { class: "actions" }, remove), changeForm(dm)]
          : h("p", { class: "muted dm-none" }, M.t("dm.none")),
        off ? h("p", { class: "muted dm-off" }, M.t("dm.off")) : storeForm(dm));
    }
    await load();
    return { el: box, heading };
  }

  M.decisionModel = { section };
})(window.Maity);
