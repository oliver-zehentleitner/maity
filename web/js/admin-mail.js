// Instance administration → Mail settings (docs/api.md §16.2, §16.3): the outgoing mail's
// host, port, sender and hourly limits with each value's source, the password only set or not,
// what is missing, the last hour's counts and a test mail. A value the environment sets is
// shown, not changed here. Only what changed is sent, and a change asks for the password or a
// code where the hub requires it (§2.8.4; js/admin-parts.js, M.settingsForm).
"use strict";
window.Maity = window.Maity || {};
(function (M) {
  const { h, append, clear, formatTime } = M.dom;
  const MAIL = "/admin/settings/mail";
  // Each field: its key, its label (read from the catalog when drawn), its kind.
  const fields = [
    ["host", () => M.t("mail.field.host"), "text"], ["port", () => M.t("mail.field.port"), "number"],
    ["tls", () => M.t("mail.field.tls"), "select"], ["username", () => M.t("mail.field.username"), "text"],
    ["from", () => M.t("mail.field.from_address"), "sender"], ["reply_to", () => M.t("mail.field.reply_to"), "email"],
    ["max_per_hour", () => M.t("mail.field.max_per_hour"), "number"],
    ["security_max_per_hour", () => M.t("mail.field.security_max_per_hour"), "number"],
    ["verification_max_per_hour", () => M.t("mail.field.verification_max_per_hour"), "number"],
    ["invitation_max_per_hour", () => M.t("mail.field.invitation_max_per_hour"), "number"],
    ["sign_in_max_per_hour", () => M.t("mail.field.sign_in_max_per_hour"), "number"],
    ["second_factor_max_per_hour", () => M.t("mail.field.second_factor_max_per_hour"), "number"],
  ];
  const warnings = {
    smtp_password_in_database: () => M.t("mail.warning.password_in_database"),
    smtp_plaintext_allowed: () => M.t("mail.warning.plaintext_allowed"),
    smtp_password_unreadable: () => M.t("mail.warning.password_unreadable"),
  };
  const REASONS = {
    set_by_environment: () => M.t("mail.reason.set_by_environment"), secret_key_missing: () => M.t("mail.reason.secret_key_missing"),
    loopback_host_only: () => M.t("mail.reason.loopback_host_only"), no_verified_address: () => M.t("mail.reason.no_verified_address"),
    invalid: () => M.t("mail.reason.invalid"), extra_forbidden: () => M.t("mail.reason.extra_forbidden"),
  };
  function mailError(err) {
    const said = M.fieldRefusal(err, { reasons: REASONS, anyCode: true });
    return said ? { message: said.message } : err;
  }
  function resultLine(value) {
    if (!value) return h("p", { class: "muted" }, M.t("mail.test.none"));
    return h("div", { class: "mail-test-result", role: "status" },
      h("p", { class: value.ok ? "ok" : "error" }, value.ok ? M.t("mail.test.sent") : M.t("mail.test.failed"),
        value.stage ? [" ", M.t("mail.test.stage", { stage: value.stage })] : "",
        value.smtp_code != null ? [" ", M.t("mail.test.smtp_code", { code: String(value.smtp_code) })] : ""),
      value.detail ? h("p", { class: "message-body" }, value.detail) : null,
      value.at ? h("p", { class: "muted" }, formatTime(value.at)) : null);
  }
  async function mailSection(ctx, section) {
    const status = M.statusLine();
    append(section, h("h2", null, M.t("mail.title")), status.el);
    const sf = M.settingsForm({ path: MAIL, label: () => M.t("admin.section.mail"), status,
      words: { stepUp: () => M.t("mail.step_up"), unchanged: () => M.t("mail.unchanged"), failed: () => M.t("mail.save_failed") } });
    let current = await sf.read(M.t("mail.read_failed"));
    if (!current) return;
    const settings = h("div"), test = h("div", { class: "mail-test" });
    append(section, settings, test);
    function draw() {
      clear(settings);
      const setOrNot = (x) => (x && x.set ? M.t("mail.set") : M.t("mail.not_set"));
      append(settings, h("p", { class: current.complete ? "muted" : "error" }, current.complete ? M.t("mail.complete")
        : M.t("mail.incomplete", { missing: M.fmt.list(current.missing || []) })),
      (current.warnings || []).map((w) => h("p", { class: "error" }, Object.hasOwn(warnings, w) ? warnings[w]() : w)),
      h("p", { class: "muted" }, M.t("mail.keys", { signing: setOrNot(current.signing_key), secret: setOrNot(current.secret_key) })));
      const form = h("form", { class: "inline-form admin-mail-form" });
      const inputs = [];
      const enabled = h("input", { id: "mail-enabled", type: "checkbox", }); enabled.checked = !!current.enabled;
      append(form, h("label", { class: "check", for: enabled.id }, enabled, " ", M.t("mail.enable")));
      fields.forEach(([key, label, type]) => {
        const field = current[key]; if (!field) return;
        const locked = field.source === "env";
        const id = "mail-" + key;
        let input, name;
        if (type === "select") {
          input = h("select", { id, disabled: locked }, [["starttls", M.t("mail.tls.starttls")], ["implicit", M.t("mail.tls.implicit")], ["none", M.t("mail.tls.none")]]
            .map(([value, text]) => h("option", { value }, text)));
          input.value = field.value || "starttls";
        } else {
          input = h("input", { id, type: type === "sender" ? "email" : type, disabled: locked, autocomplete: "off" });
          input.value = type === "sender" ? (field.value || {}).address || "" : field.value == null ? "" : String(field.value);
        }
        append(form, h("label", { for: id }, label()), input);
        if (type === "sender") {
          name = h("input", { id: id + "-name", disabled: locked, autocomplete: "off" }); name.value = (field.value || {}).name || "";
          append(form, h("label", { for: name.id }, M.t("mail.field.from_name")), name);
        }
        append(form, h("p", { class: "hint" }, field.source === "env" ? M.t("mail.source.env")
          : type === "select" ? M.t("mail.source", { source: field.source }) : M.t("mail.source.default", { source: field.source })));
        inputs.push({ key, type, input, name, locked, before: input.value, nameBefore: name && name.value });
      });
      const passwordLocked = (current.password || {}).source === "env";
      const password = h("input", { id: "mail-password", type: "password", autocomplete: "new-password", disabled: passwordLocked });
      const remove = h("input", { id: "mail-password-remove", type: "checkbox", disabled: passwordLocked });
      append(form, h("label", { for: password.id }, M.t("mail.password.new")), password,
        h("p", { class: "hint" }, passwordLocked
          ? M.t("mail.password.env", { state: setOrNot(current.password) })
          : M.t("mail.password.hint", { state: setOrNot(current.password) })),
        h("label", { class: "check", for: remove.id }, remove, " ", M.t("mail.password.remove")));
      const save = h("button", { type: "submit" }, M.t("mail.save"));
      // A sensitive call (§2.8.4: PATCH /admin/settings/*): the second factor asked for here when the hub wants it.
      const stepSlot = h("div", { class: "step-up-slot", hidden: true });
      append(form, stepSlot, save);
      form.addEventListener("submit", sf.submit({
        button: save, line: status, slot: stepSlot,
        collect: () => {
          const body = {};
          if (enabled.checked !== !!current.enabled) body.enabled = enabled.checked;
          for (const item of inputs) {
            const { key, type, input, name, locked, before, nameBefore } = item;
            if (locked || (input.value === before && (!name || name.value === nameBefore))) continue;
            const value = input.value.trim();
            if (type === "number" && value && !/^\d+$/.test(value)) { status.fail(M.t("settings.not_saved"), { message: M.t("mail.whole_number", { key }) }); return { bad: input }; }
            body[key] = !value ? null : type === "number" ? Number(value)
              : type === "sender" ? { address: value, name: name.value.trim() || null } : value;
          }
          if (!passwordLocked) {
            if (remove.checked && password.value) { status.fail(M.t("settings.not_saved"), { message: M.t("mail.password.both") }); return { bad: null }; }
            if (remove.checked) body.password = null;
            else if (password.value) body.password = password.value;
          }
          return { patch: body };
        },
        shown: mailError,
        saved: (answer) => { current = answer; draw(); status.ok(M.t("mail.saved")); },
        // The password is sent once, then dropped: not kept in the field and not in the patch.
        spent: (patch) => { password.value = ""; delete patch.password; },
      }));
      append(settings, form, h("p", { class: "muted" }, M.t("mail.last_hour", {
        notifications: M.t("mail.count.notifications", { count: current.sent_last_hour || 0 }),
        security: M.t("mail.count.security", { count: current.security_sent_last_hour || 0 }),
        sign_in: M.t("mail.count.sign_in", { count: current.sign_in_sent_last_hour || 0 }),
        failures: M.t("mail.count.failures", { count: current.failed_last_hour || 0 }),
        queued: M.t("mail.count.queued", { count: current.security_queued || 0 }),
      })), h("p", { class: "muted mail-last-hour-own" }, M.t("mail.last_hour_own", {
        // The kinds with a budget of their own (§16.2): verification and invitation mails wait
        // over it, second-factor mails are dropped.
        verification: M.t("mail.count.verification", { count: current.verification_sent_last_hour || 0 }),
        invitation: M.t("mail.count.invitation", { count: current.invitation_sent_last_hour || 0 }),
        second_factor: M.t("mail.count.second_factor", { count: current.second_factor_sent_last_hour || 0 }),
        dropped: M.t("mail.count.second_factor_dropped", { count: current.second_factor_dropped_last_hour || 0 }),
        waiting: M.t("mail.count.waiting", { count: (current.verification_queued || 0) + (current.invitation_queued || 0) }),
      })));
      drawTest();
    }
    function drawTest() {
      clear(test);
      const outcome = h("div", null, resultLine(current.last_test));
      const sending = M.statusLine();
      // The recipient is optional: without one the hub sends to the admin's own
      // verified address (§16.3) and refuses with no_verified_address when there is none.
      const to = h("input", { id: "mail-test-to", type: "email", autocomplete: "email", "aria-describedby": "mail-test-to-hint" });
      const button = h("button", { type: "submit", disabled: !current.complete }, M.t("mail.test.send"));
      append(test, h("h3", null, M.t("mail.test.title")), h("p", { class: "hint" }, M.t("mail.test.hint")),
        h("form", { class: "inline-form admin-mail-test", onsubmit: async (e) => {
          e.preventDefault(); if (button.disabled) return;
          button.disabled = true; sending.busy(M.t("mail.test.sending"));
          try { const result = await M.api.post(MAIL + "/test", to.value.trim() ? { to: to.value.trim() } : {}); current.last_test = result; append(clear(outcome), resultLine(result)); sending.done(); }
          catch (err) { sending.fail(M.t("mail.test.send_failed"), mailError(err)); }
          finally { button.disabled = !current.complete; }
        } }, h("label", { for: to.id }, M.t("mail.test.recipient")), to,
          h("span", { class: "hint", id: "mail-test-to-hint" }, M.t("mail.test.recipient_hint")), button, sending.el), outcome);
    }
    draw();
  }
  M.adminMail = { section: mailSection };
})(window.Maity);
