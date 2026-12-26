// Users of this hub, the Users section of /admin (docs/api.md §16.1;
// js/instance-admin.js shows it to the instance admin only): the humans of the
// instance for its admin — counts and times, never content. Each shows its
// sign-in address (§16.1, `email`), with a copy button. Searchable by current or
// earlier handle, name or address; paged by the hub's cursor.
// "Reset two-factor sign-in" (§2.8.3, §2.8.7) mails the person a link; only
// their press on its button changes anything. "Edit limits" sets the account's
// own attachment storage per project (§16.5.1, §8.7.1).
// Being the instance admin opens no project: this view links nowhere into
// one.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatAgo, formatTime } = M.dom;

  const PAGE = 50;
  const SEARCH_MS = 300;
  const REASON_MAX = 1024; // the hub's limit (§2.8.3)

  // The hub's refusals of a reset, in words (§2.8.3).
  function resetSaid(err) {
    if (err.details && err.details.reason === "own_account") return { message: M.t("users.reset.refused.own") };
    if (err.code === "mail_not_configured") return { message: M.t("users.reset.refused.no_mail") };
    if (err.code === "address_unverified") return { message: M.t("users.reset.refused.no_address") };
    if (err.code === "conflict") return { message: M.t("users.reset.refused.not_enrolled") };
    if (err.code === "rate_limited") return { message: M.t("users.reset.refused.rate_limited") };
    if (err.code === "invalid") return { message: M.t("users.reset.refused.reason") };
    return err;
  }

  // The form under the list, for one person: the reason, what it does, and whom to ask first.
  function resetForm(user, opener, close) {
    const status = M.statusLine();
    const slot = h("div", { class: "step-up-slot" });
    const reason = h("textarea", { id: "user-reset-reason", rows: "3", maxlength: String(REASON_MAX), required: true });
    const send = h("button", { type: "submit", class: "primary" }, M.t("users.reset.send"));
    const leave = () => { close(); if (opener.isConnected !== false) opener.focus(); };
    const form = h("form", { class: "user-reset", "aria-labelledby": "user-reset-title", onsubmit: async (e) => {
      e.preventDefault();
      const said = reason.value.trim();
      if (!said) { status.fail(M.t("users.reset.not_sent"), { message: M.t("users.reset.reason_needed") }); return; }
      send.disabled = true;
      status.busy(M.t("users.reset.sending"));
      try {
        const answer = await M.stepUp.run(
          () => M.api.post("/admin/users/" + encodeURIComponent(user.id) + "/second-factor/reset", { reason: said }),
          slot, M.t("users.reset.what"));
        reason.value = "";
        status.ok(M.t("users.reset.sent", { name: user.display_name, when: formatTime(answer.expires_at) }));
      } catch (err) {
        if (err.code === "cancelled") status.done();
        else status.fail(M.t("users.reset.not_sent"), resetSaid(err));
      } finally {
        send.disabled = false;
      }
    } },
    h("h3", { id: "user-reset-title" }, M.t("users.reset.title", { name: user.display_name })),
    h("p", null, M.t("users.reset.explain")),
    h("p", { class: "flag" }, M.t("users.reset.confirm_first")),
    h("label", { for: "user-reset-reason" }, M.t("users.reset.reason")), reason,
    h("p", { class: "hint" }, M.t("users.reset.reason_hint")),
    h("div", { class: "actions" }, send, h("button", { type: "button", onclick: leave }, M.t("users.reset.close"))),
    slot, status.el);
    return { form, reason };
  }

  // The limits of one account (§16.5.1), under the list as the reset is: the share of attachment
  // storage this human, their agents' uploads included, may hold in each project (§8.7.1). A value
  // set here comes before the hub's, wherever that is set; the hub's value again is null. In MiB
  // here, bytes for the hub, 1 MiB to 1 PiB, or no limit. Only a change is sent, through the
  // password or a code where the hub asks for it (§2.8.4). The account's other overrides of
  // §16.5.1 are not edited here yet.
  const MIB = 1024 * 1024;
  const SHARE = "max_attachment_storage_per_human";
  const SHARE_MAX = 1024 * 1024 * 1024; // 1 PiB in MiB
  const inMib = (bytes) => Math.round((bytes / MIB) * 100) / 100;
  function limitsForm(user, opener, close) {
    const path = "/admin/users/" + encodeURIComponent(user.id) + "/limits";
    const status = M.statusLine();
    const slot = h("div", { class: "step-up-slot" });
    slot.hidden = true;
    const body = h("div");
    const leave = () => { close(); if (opener.isConnected !== false) opener.focus(); };
    const title = h("h3", { id: "user-limits-title", tabindex: "-1" }, M.t("users.limits.title", { name: user.display_name }));
    const box = h("section", { class: "user-limits", "aria-labelledby": "user-limits-title" },
      title, h("p", null, M.t("users.limits.intro")), status.el, slot, body,
      h("div", { class: "actions" }, h("button", { type: "button", onclick: leave }, M.t("users.reset.close"))));
    // The save's steps as every settings form takes them (js/admin-parts.js, M.settingsForm).
    const sf = M.settingsForm({ path, label: () => M.t("users.limits.title", { name: user.display_name }), status,
      words: { stepUp: () => M.t("limits.step_up") } });

    function draw(view, said) {
      clear(body);
      const v = view[SHARE] || { override: null, value: null, source: "default" };
      const mode = h("select", { id: "user-limits-mode" },
        h("option", { value: "instance" }, M.t("users.limits.mode.instance")),
        h("option", { value: "number" }, M.t("limits.mode.number")),
        h("option", { value: "unlimited" }, M.t("limits.mode.unlimited")));
      mode.value = v.override === null ? "instance" : v.override === "unlimited" ? "unlimited" : "number";
      const number = h("input", { id: "user-limits-share", type: "number", min: "1", max: String(SHARE_MAX), step: "1",
        "aria-describedby": "user-limits-share-hint user-limits-share-error" });
      // An override that is no whole MiB (set in bytes) is shown rounded and kept unless typed into.
      const shown = typeof v.override === "number" ? String(inMib(v.override)) : "";
      number.value = shown;
      let touched = false;
      number.addEventListener("input", () => { touched = true; });
      const showNumber = () => { number.hidden = mode.value !== "number"; };
      mode.addEventListener("change", showNumber);
      showNumber();
      const now = v.value === "unlimited" ? M.t("users.limits.now_unlimited")
        : typeof v.value === "number" ? M.t("users.limits.now", { size: M.fmt.number(inMib(v.value), { maximumFractionDigits: 2 }) }) : "";
      const who = v.updated_by ? (v.updated_by.handle ? "@" + v.updated_by.handle : v.updated_by.id) : null;
      const from = v.source === "account_override"
        ? (who && v.updated_at ? M.t("users.limits.override_by", { who, when: formatTime(v.updated_at) }) : M.t("users.limits.override"))
        // The instance's value and its source; one the environment sets is overridden here too (§16.5.1).
        : M.t("settings.source", { source: M.settingsForm.source(v.source) });
      const error = h("p", { class: "field-error", id: "user-limits-share-error", role: "alert" });
      const formStatus = M.statusLine();
      const save = h("button", { type: "submit", class: "primary" }, M.t("users.limits.save"));
      append(body, h("form", { class: "user-limits-form", novalidate: true, onsubmit: sf.submit({
        button: save, line: formStatus, slot,
        collect: () => {
          error.textContent = "";
          number.removeAttribute("aria-invalid");
          let want;
          if (mode.value === "instance") want = null;
          else if (mode.value === "unlimited") want = "unlimited";
          else if (typeof v.override === "number" && !touched && number.value === shown) want = v.override;
          else {
            const n = Number(number.value);
            if (!Number.isInteger(n) || n < 1 || n > SHARE_MAX) {
              error.textContent = M.t("limits.error.invalid_project_storage");
              number.setAttribute("aria-invalid", "true");
              return { bad: number };
            }
            want = n * MIB;
          }
          return { patch: want === v.override ? {} : { [SHARE]: want } };
        },
        // Out of range is said at the field; any other refusal in the form's status line.
        refused: (err) => {
          if ((M.dom.invalidFields(err) || {})[SHARE] !== "out_of_range") return false;
          error.textContent = M.t("limits.error.invalid_project_storage");
          return true;
        },
        saved: (answer) => draw(answer, M.t("settings.saved")),
      }) },
      h("fieldset", { class: "limits-field field-stack" },
        h("legend", null, M.t("users.limits.share")),
        h("label", { for: "user-limits-mode" }, M.t("limits.mode")), mode,
        h("label", { for: "user-limits-share", class: "visually-hidden" }, M.t("users.limits.share")), number,
        h("p", { class: "hint", id: "user-limits-share-hint" }, M.t("users.limits.share.hint")),
        h("p", { class: "muted user-limits-now" }, now, " ", from),
        error),
      save, formStatus.el));
      if (said) append(body, h("p", { class: "ok", role: "status" }, said));
    }

    async function load() {
      status.busy(M.t("users.loading"));
      try {
        const view = await M.api.get(path);
        status.done();
        draw(view);
      } catch (err) {
        status.fail(M.t("users.limits.read_failed"), err);
      }
    }
    return { box, title, load };
  }

  async function section(ctx, root) {
    const status = M.statusLine();
    const box = h("div", { class: "users-box" });
    const more = h("div", { class: "actions" });
    const q = h("input", { id: "users-q", type: "search", maxlength: "64", autocomplete: "off", spellcheck: "false" });
    // No filter by disabled accounts: the hub lists none (an account is not disabled before the
    // accounts design, §16.1), so the choice would only ever show an empty list or all of them.
    const filterNow = () => ({ q: q.value.trim() });

    // One form at a time; it stays when the list below it is searched or paged.
    const resetBox = h("div");
    function openReset(user, opener) {
      const { form, reason } = resetForm(user, opener, () => clear(resetBox));
      append(clear(resetBox), form);
      reason.focus();
    }

    // A row's button says whose row it acts on: its accessible name is its visible text, then
    // the name (WCAG 2.5.3, axe's label-content-name-mismatch), put together here so that no
    // translation can word the two apart.
    function rowButton(user, visible, onclick) {
      return h("button", { type: "button", class: "small", "aria-label": visible + ": " + user.display_name, onclick }, visible);
    }

    function resetButton(user) {
      const button = rowButton(user, M.t("users.reset.button"),() => openReset(user, button));
      return button;
    }

    // The account's limits in the same place, the one form open at a time.
    function openLimits(user, opener) {
      const { box: limits, title, load: read } = limitsForm(user, opener, () => clear(resetBox));
      append(clear(resetBox), limits);
      title.focus();
      read();
    }
    function limitsButton(user) {
      const button = rowButton(user, M.t("users.limits.button"),() => openLimits(user, button));
      return button;
    }

    // The sign-in address with a copy button; "—" when the
    // account has none.
    function emailCell(user) {
      if (!user.email) return "—";
      const copy = M.dom.copyButton(() => user.email, {
        label: M.t("users.email.copy"), done: () => M.t("users.email.copied"), failed: () => M.t("users.email.copy_failed"),
        attrs: { class: "small", "aria-label": M.t("users.email.copy_label", { name: user.display_name }) } });
      return [h("span", { class: "user-email" }, user.email), " ", copy];
    }

    function draw(rows, { next }) {
      const n = rows.length;
      const col = {
        name: M.t("users.column.name"), email: M.t("users.column.email"), admin: M.t("users.column.admin"), status: M.t("users.column.status"), created: M.t("users.column.created"),
        last_signin: M.t("users.column.last_signin"), last_seen: M.t("users.column.last_seen"), projects: M.t("users.column.projects"), agents: M.t("users.column.agents"),
      };
      append(clear(box),
        h("p", { class: "muted" }, n ? (next ? M.t("users.count_more", { count: n }) : M.t("users.count", { count: n })) : M.t("users.none")),
        n ? h("div", { class: "table-wrap", tabindex: "0", role: "region", "aria-label": M.t("users.table") },
          h("table", { class: "users card-table", role: "table", "aria-label": M.t("users.table") },
            h("thead", { role: "rowgroup" }, h("tr", { role: "row" },
              [col.name, col.email, col.admin, col.status, col.created, col.last_signin, col.last_seen, col.projects, col.agents, M.t("users.reset.column"), M.t("users.limits.column")]
                .map((t) => h("th", { scope: "col", role: "columnheader" }, t)))),
            h("tbody", { role: "rowgroup" }, rows.map((u) => h("tr", { role: "row", class: u.disabled ? "disabled" : "" },
              h("th", { scope: "row", role: "rowheader", "data-label": col.name, tabindex: "-1" },
                h("span", { class: "user-name" }, u.display_name), h("span", { class: "muted" }, " @" + u.handle),
                u.id === ctx.me.id ? h("span", { class: "muted" }, " " + M.t("users.you")) : null),
              h("td", { role: "cell", "data-label": col.email }, emailCell(u)),
              h("td", { role: "cell", "data-label": col.admin }, u.instance_admin ? M.t("users.instance_admin") : "—"),
              h("td", { role: "cell", "data-label": col.status }, u.disabled ? M.t("users.state.disabled") : M.t("users.state.active")),
              h("td", { role: "cell", "data-label": col.created }, formatTime(u.created_at)),
              h("td", { role: "cell", "data-label": col.last_signin }, u.last_login_at ? formatAgo(u.last_login_at) : M.t("users.never")),
              h("td", { role: "cell", "data-label": col.last_seen }, u.last_seen_at ? formatAgo(u.last_seen_at) : M.t("users.never")),
              h("td", { role: "cell", "data-label": col.projects }, String(u.memberships)),
              h("td", { role: "cell", "data-label": col.agents }, String(u.agents)),
              h("td", { role: "cell", "data-label": M.t("users.reset.column") }, u.id === ctx.me.id
                ? h("span", { class: "muted" }, M.t("users.reset.own"))
                : resetButton(u)),
              h("td", { role: "cell", "data-label": M.t("users.limits.column") }, limitsButton(u))))))) : null);
    }

    // Paged by the hub's cursor; a newer search wins over an older answer still on its way (js/admin-parts.js).
    const list = M.pagedList({
      path: "/admin/users", params: (filter) => ({ q: filter.q }), limit: PAGE, draw,
      more: { into: more, label: () => M.t("users.load_more") },
      busy: (cursor) => status.busy(cursor ? M.t("users.loading_more") : M.t("users.loading")),
      done: (cursor, before) => {
        status.done();
        // Load more is gone or redrawn: the focus goes to the first new row.
        if (cursor && list.items.length > before) {
          const first = box.querySelectorAll("tbody tr")[before];
          if (first) first.querySelector("th").focus();
        }
      },
      failed: (err) => status.fail(M.t("users.read_failed"), err),
      idle: () => status.done(),
    });

    let timer = null;
    q.addEventListener("input", () => {
      list.stop();
      window.clearTimeout(timer);
      timer = window.setTimeout(() => list.read(filterNow()), SEARCH_MS);
    });

    append(root, h("h2", null, M.t("users.title")),
      h("p", { class: "muted" }, M.t("users.intro")),
      h("form", { class: "admin-filter", role: "search", onsubmit: (e) => { e.preventDefault(); list.stop(); list.read(filterNow()); } },
        h("label", { for: "users-q" }, M.t("users.search")), q),
      status.el, box, more, resetBox);
    await list.read(filterNow());
  }

  M.adminUsers = { section };
})(window.Maity);
