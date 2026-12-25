// Sessions (docs/api.md §2.6.5, §2.6.7; /account/security/sessions): where the
// human is signed in, with "This was me" for a sign-in alert, End per
// session and End all other sessions, which passed the second factor (§2.8.7),
// the ended ones of the last 30 days,
// and a held address change (§2.6.3) to approve or reject. What this
// session may do follows the hub's rules, said before it is tried: one not
// in good standing ends no session in good standing, and while under an
// hour old no older one. The banner of a mail or provider sign-in shows in
// every other session, on every page, while the session it reports is not
// confirmed and it, or one that session approved, is still active, read or
// not (§2.6.5, §2.11.3).
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatTime, formatAgo } = M.dom;

  const HOUR = 3600 * 1000;
  const OK_BADGE = "badge ok";
  // A sign-in provider's name (§2.11), for the login page's buttons and the sessions alike: a fixed
  // map, never the hub's label, and the raw id for any other, so that a session of a provider since
  // switched off or unknown to this page still says which it was (web/context/account.md).
  const PROVIDER_LABELS = { github: "GitHub", gitlab: "GitLab" };
  const providerLabel = (id) => (Object.hasOwn(PROVIDER_LABELS, id) ? PROVIDER_LABELS[id] : String(id));
  // How a session signed in, and how it ended, in words from the catalog when drawn; a provider
  // sign-in by the provider's name.
  const METHOD_WORDS = {
    password: () => M.t("sessions.method.password"), device_code: () => M.t("sessions.method.device_code"),
    email_link: () => M.t("sessions.method.email_link"), email_code: () => M.t("sessions.method.email_code"),
    register: () => M.t("sessions.method.register"),
    provider: (s) => providerLabel(s.provider || s.method),
  };
  const ENDED_LINES = {
    logout: (o) => M.t("sessions.ended.logout", o), revoked: (o) => M.t("sessions.ended.revoked", o),
    end_others: (o) => M.t("sessions.ended.end_others", o), expired: (o) => M.t("sessions.ended.expired", o),
    password_change: (o) => M.t("sessions.ended.password_change", o),
    second_factor_reset: (o) => M.t("sessions.ended.second_factor_reset", o),
  };
  const methodOf = (s) => (Object.hasOwn(METHOD_WORDS, s.method) ? METHOD_WORDS[s.method](s) : s.method);
  // A session's line: how and when it signed in, last seen, and who approved it, as one sentence.
  function lineOf(s, sessions) {
    const o = { method: methodOf(s), when: formatTime(s.created_at), from: s.created ? s.created.ip : s.ip, ago: formatAgo(s.last_seen_at), ip: s.ip };
    if (!s.approved_by) return M.t("sessions.line", o);
    return M.t("sessions.line.approved", Object.assign(o, { approver: device(sessions.find((x) => x.id === s.approved_by) || {}) }));
  }
  // When and from which session an address change was asked, as one sentence.
  function askedFrom(held, from) {
    const o = { when: formatTime(held.requested_at), device: device(from), ip: from.created ? from.created.ip : from.ip };
    return from.good_standing ? M.t("sessions.address.asked_from", o) : M.t("sessions.address.asked_from_unconfirmed", o);
  }
  // The sign-ins the banner reports (§2.6.5): every mail sign-in, and every provider sign-in, which
  // §2.11.3 makes an alert under the same rules.
  const ALERTED = ["email_link", "email_code", "provider"];

  // The hub's refusals, in words (§2.6.5, §2.6.3).
  function said(err) {
    const why = err.details && err.details.reason;
    if (why === "not_in_good_standing") return { message: M.t("sessions.refused.not_in_good_standing") };
    if (why === "not_earlier") return { message: M.t("sessions.refused.not_earlier") };
    if (why === "session_too_new") return { message: M.t("sessions.refused.too_new") };
    if (err.code === "conflict") return { message: M.t("sessions.refused.conflict") };
    return err;
  }

  // Every unread security item: the hub's pinned block (§18.2), the newest 50.
  async function unreadAlerts() {
    return (await M.api.get("/me/notifications?limit=0")).pinned || [];
  }

  // What the hub has: the sessions (ended ones too), the unread security items and the notification
  // settings, which carry a held address change. The three are read together. The first two
  // are what the page stands on: a failed read of either fails the draw. The settings are read
  // apart: a failed read is kept as `settingsError`, so the held change is said to be unreadable
  // rather than left out (§2.6.3).
  async function load() {
    // Started together. Each outcome is kept apart as soon as its read starts, so no read that fails
    // while another is still pending is left unhandled. The outcomes are then awaited and checked one
    // after another, in the order the reads were made before they ran together: the sessions, then
    // the alerts, then the settings. A failed sessions read is said before a failed alerts read,
    // whichever of them fails first, and a failed sessions or alerts read is said as soon as it is
    // known, without waiting for a later read that may be slow or never answer. A failed settings
    // read is kept as `settingsError`.
    const settled = (read) => read.then((value) => ({ ok: true, value }), (error) => ({ ok: false, error }));
    const listedRead = settled(M.api.get("/auth/sessions?ended=true"));
    const alertsRead = settled(unreadAlerts());
    const settingsRead = settled(M.api.get("/me/notification-settings"));
    const listed = await listedRead;
    if (!listed.ok) throw listed.error;
    const alerts = await alertsRead;
    if (!alerts.ok) throw alerts.error;
    const settings = await settingsRead;
    const sessions = listed.value.items;
    return { sessions, alerts: alerts.value, settings: settings.ok ? settings.value : null, settingsError: settings.ok ? null : settings.error,
      current: sessions.find((s) => s.current) || null };
  }

  // Times as instants, on the hub's clock (M.api.now carries its offset).
  const at = (iso) => Date.parse(iso);
  const young = (s, hours) => M.api.now() - at(s.created_at) < hours * HOUR;
  const device = (s) => M.t("sessions.device", { browser: s.browser || M.t("sessions.device.browser_unknown"), os: s.os || M.t("sessions.device.os_unknown") });
  // Whether this session may mark the alert read, or confirm the sign-in it
  // reports (§2.6.5, §18.3): one in good standing that existed before what
  // it reports, never the reported session itself. An alert with no
  // session (an address change) is judged by its time; the hub also
  // refuses the session that made the change, which the page cannot see,
  // so its answer (`skipped`) is checked afterwards.
  function mayConfirm(cur, alert, reported) {
    if (!cur || !cur.good_standing) return false;
    if (reported) return reported.id !== cur.id && at(cur.created_at) < at(reported.created_at);
    return at(cur.created_at) < at(alert.at);
  }
  // "This was me" is offered for a sign-in that is active and not confirmed,
  // where this session may confirm it (§2.6.5); reading never confirms it.
  const mayConfirmSession = (cur, s) => !!s && !s.ended_at && !s.good_standing && mayConfirm(cur, null, s);
  // Only an address change is guarded (§18.3): every other security alert
  // may be marked read from any session. A sign-in is no alert (§2.6.5).
  const ADDRESS = (a) => !!a.target && a.target.type === "settings" && a.target.id === "notifications";
  function mayMark(cur, alert) {
    return ADDRESS(alert) ? mayConfirm(cur, alert, null) : !!cur;
  }
  // Why End is not offered for a session, or null when it is (§2.6.5).
  function cannotEnd(cur, s) {
    if (!cur || s.current || cur.good_standing) return null;
    if (s.good_standing) return M.t("sessions.cannot_end.confirm_first");
    if (young(cur, 1) && at(s.created_at) < at(cur.created_at)) return M.t("sessions.cannot_end.too_new");
    return null;
  }
  // The sessions a session approved by device code, and theirs in turn.
  function approvedBy(sessions, s) {
    const direct = sessions.filter((x) => x.approved_by === s.id);
    return direct.concat(...direct.map((x) => approvedBy(sessions, x)));
  }
  // What keeps a sign-in's banner up: the session, or one it approved, still active.
  const liveOf = (sessions, s) => [s].concat(approvedBy(sessions, s)).filter((x) => !x.ended_at);

  // "This was me" on a sign-in (§2.6.5); it marks nothing read, a sign-in
  // being no bell item.
  async function confirm(s) {
    await M.api.post("/auth/sessions/" + encodeURIComponent(s.id) + "/confirm", {});
  }
  // Mark notifications read (POST /me/notifications/read, §18.3), the one call for the bell, the
  // notifications page and this section. The hub answers 200 and names in `skipped` what this
  // session may not mark. The answer is handed on as the hub gave it, and each place reads `skipped`
  // as it did before: the section and the bell read it from the answer itself, so an answer with no
  // body (204, or a JSON null) is a failure there; the notifications page tolerates it.
  async function markRead(body) {
    return M.api.post("/me/notifications/read", body);
  }
  // The current session, read without the ended ones (which are 30 days more): what a place needs that
  // only judges an alert against this session. Null when none is current; a failed read rejects.
  async function current() {
    return (await M.api.get("/auth/sessions")).items.find((s) => s.current) || null;
  }
  // Mark an alert read without confirming anything (§18.3), or say why not.
  async function markAlert(alert) {
    const answer = await markRead({ ids: [alert.id] });
    const left = (answer.skipped || []).find((x) => x.id === alert.id);
    if (left) throw Object.assign(new Error(M.t("sessions.mark_read.refused")), { details: { reason: left.reason } });
  }
  async function end(s) {
    await M.api.del("/auth/sessions/" + encodeURIComponent(s.id));
  }

  // The account's section; it redraws in place after each change.
  async function section(ctx) {
    const heading = h("h3", { id: "sessions-heading", class: "sessions-heading", tabindex: "-1" }, M.t("sessions.title"));
    const box = h("section", { class: "sessions", "aria-labelledby": "sessions-heading" });
    const status = M.statusLine();
    status.el.setAttribute("tabindex", "-1");
    const body = h("div");
    // Approving a held address change is a sensitive call (§2.8.4): the second factor is asked
    // for here, outside the list a redraw replaces.
    const stepSlot = h("div", { class: "step-up-slot", hidden: true });
    append(box, heading,
      h("p", { class: "muted" }, M.t("sessions.hint")),
      body, stepSlot, status.el);

    // A change, then the list again; the status line says what happened.
    // done is the words, or a function of what was read afterwards.
    async function act(busy, fn, done) {
      status.busy(busy);
      try {
        await fn();
      } catch (err) {
        if (err.code === "cancelled") { status.done(); return; }
        // A change replaced meanwhile: the one that replaced it is shown.
        if (err.code === "conflict") await draw();
        status.fail(M.t("sessions.not_done"), said(err));
        status.el.focus();
        return;
      }
      const data = await draw();
      status.ok(typeof done === "function" ? done(data) : done);
      status.el.focus();
    }

    // "This was me" for a sign-in this session may confirm.
    const confirmButton = (cur, s, label) => (mayConfirmSession(cur, s)
      ? h("button", { type: "button", class: "small", "aria-label": M.t("sessions.this_was_me.label", { what: label }),
        onclick: () => act(M.t("sessions.confirming"), () => confirm(s), M.t("sessions.confirmed", { what: label })) }, M.t("sessions.this_was_me"))
      : null);
    // "Mark read" for an alert with no sign-in in the list to confirm.
    const markButton = (cur, alert, label) => (mayMark(cur, alert, null)
      ? h("button", { type: "button", class: "small", "aria-label": M.t("sessions.mark_read.label", { what: label }),
        onclick: () => act(M.t("sessions.marking"), () => markAlert(alert), M.t("sessions.marked_read", { what: label })) }, M.t("sessions.mark_read"))
      : null);

    async function draw() {
      let data;
      try {
        data = await load();
      } catch (err) {
        append(clear(body), h("p", { class: "send-status failed" }, M.t("sessions.read_failed", { reason: err.message })));
        return null;
      }
      const { sessions, alerts, settings, settingsError, current: cur } = data;
      const active = sessions.filter((s) => !s.ended_at);
      const ended = sessions.filter((s) => s.ended_at);
      const others = active.filter((s) => !s.current);
      const othersBlocked = cur && !cur.good_standing && young(cur, 1);
      const row = (s) => {
        const why = cannotEnd(cur, s);
        return h("li", { class: "session" + (s.current ? " current" : ""), "data-session": s.id },
          h("div", { class: "session-head" },
            h("strong", null, device(s)), s.current ? h("span", { class: "badge" }, M.t("sessions.this_browser")) : null,
            h("span", { class: s.good_standing ? OK_BADGE : "badge warn" }, s.good_standing ? M.t("sessions.confirmed_badge") : M.t("sessions.unconfirmed_badge")),
            s.second_factor ? h("span", { class: OK_BADGE }, M.t("sessions.second_factor_badge")) : null),
          h("p", { class: "muted" }, lineOf(s, sessions)),
          s.current ? null : h("div", { class: "actions" },
            confirmButton(cur, s, device(s)),
            h("button", { type: "button", class: "small", disabled: why ? true : null, "aria-describedby": why ? "why-" + s.id : null,
              "aria-label": M.t("sessions.end.label", { device: device(s) }),
              onclick: () => act(M.t("sessions.ending"), () => end(s), M.t("sessions.ended_one", { device: device(s) })) }, M.t("sessions.end")),
            why ? h("p", { class: "hint", id: "why-" + s.id }, why) : null));
      };
      // An ended session is confirmed by nobody (§2.6.5).
      const endedRow = (s) => h("li", { class: "muted", "data-session": s.id },
        Object.hasOwn(ENDED_LINES, s.ended_by) ? ENDED_LINES[s.ended_by]({ device: device(s), when: formatTime(s.ended_at) })
          : M.t("sessions.ended.other", { device: device(s), how: s.ended_by, when: formatTime(s.ended_at) }));
      // The unread security alerts (an address change, §2.6.3); a sign-in is none (§2.6.5).
      const loose = alerts;
      append(clear(body),
        h("ul", { class: "session-list" }, active.map(row)),
        others.length ? h("div", { class: "actions" },
          h("button", { type: "button", disabled: othersBlocked ? true : null, "aria-describedby": othersBlocked ? "why-end-others" : null,
            onclick: () => act(M.t("sessions.ending"), () => M.api.post("/auth/sessions/end-others", {}),
              cur && !cur.good_standing ? M.t("sessions.ended_others.unconfirmed") : M.t("sessions.ended_others")) }, M.t("sessions.end_others")),
          othersBlocked ? h("p", { class: "hint", id: "why-end-others" }, M.t("sessions.cannot_end.too_new"))
            : cur && !cur.good_standing ? h("p", { class: "hint" }, M.t("sessions.end_others.unconfirmed_hint")) : null) : null,
        loose.length ? [h("h4", null, M.t("sessions.other_alerts")), h("ul", { class: "session-alerts" }, loose.map((a) => h("li", { "data-alert": a.id },
          a.title, h("span", { class: "muted" }, " · " + formatTime(a.at)), " ", markButton(cur, a, a.title))))] : null,
        ended.length ? h("details", { class: "sessions-ended" },
          h("summary", null, M.t("sessions.ended_list", { count: ended.length })),
          h("ul", null, ended.map(endedRow))) : null,
        addressChange(cur, sessions, settings, settingsError, act, stepSlot));
      return data;
    }
    // Crossing an hour or a day of age changes what this session may do
    // (§2.6.5, §2.6.3): checked each minute, drawn again when it did.
    const ageOf = (data) => (data && data.current ? [young(data.current, 1), young(data.current, 24)].join() : "");
    let last = await draw();
    let lastAge = ageOf(last);
    ctx.every(60 * 1000, async () => {
      if (!last || ageOf(last) === lastAge) return;
      last = await draw();
      lastAge = ageOf(last);
    });
    return { el: box, heading };
  }

  // A held address change (§2.6.3): approve needs good standing and a
  // session at least a day old, reject good standing; both name the change.
  // Which session asked is said: the 24-hour rule exists for a change filed
  // from a session that is not confirmed.
  // A decision this section exists for is never left out unsaid: where the settings could not be
  // read, a line says so, with the reason, in the place of the block.
  function addressChange(cur, sessions, settings, settingsError, act, stepSlot) {
    if (settingsError) {
      return h("p", { class: "send-status failed address-change-unread", role: "status" },
        M.t("sessions.address.read_failed", { reason: (settingsError && settingsError.message) || String(settingsError) }));
    }
    const held = settings && settings.email && settings.email.address_change;
    if (!held) return null;
    const names = { id: held.id, address: held.address };
    const from = sessions.find((s) => s.id === held.session_id);
    const why = !cur || !cur.good_standing ? M.t("sessions.address.confirmed_only")
      : young(cur, 24) ? M.t("sessions.address.too_new") : null;
    return h("div", { class: "address-change", role: "group", "aria-labelledby": "address-change-title" },
      h("h4", { id: "address-change-title" }, M.t("sessions.address.title")),
      h("p", null, held.address === null ? M.t("sessions.address.remove") : M.t("sessions.address.change", { address: held.address }),
        h("span", { class: "muted" }, " · ", !from ? M.t("sessions.address.asked", { when: formatTime(held.requested_at) })
          : askedFrom(held, from))),
      h("div", { class: "actions" },
        h("button", { type: "button", class: "small", disabled: why ? true : null,
          onclick: () => act(M.t("sessions.address.approving"), () => M.stepUp.run(() => M.api.post("/me/notification-settings/email/address-change/approve", names), stepSlot, M.t("sessions.address.step_up")), M.t("sessions.address.approved")) }, M.t("sessions.address.approve")),
        h("button", { type: "button", class: "small", disabled: !cur || !cur.good_standing ? true : null,
          onclick: () => act(M.t("sessions.address.rejecting"), () => M.stepUp.run(() => M.api.post("/me/notification-settings/email/address-change/reject", names), stepSlot, M.t("sessions.address.step_up")), M.t("sessions.address.rejected")) }, M.t("sessions.address.reject"))),
      why ? h("p", { class: "hint" }, why) : null);
  }

  // What the banner stands on, read on every page (tsk-g776fdyg6ekc): the active sessions. The
  // ended ones (16–18 kB more) are read only when an active session was approved by one that is
  // not among them: an ended mail sign-in keeps its banner up through what it approved, and that
  // chain may run through ended sessions. Any other ended session shows nothing in the banner.
  async function bannerSessions() {
    const live = (await M.api.get("/auth/sessions")).items;
    const ids = new Set(live.map((s) => s.id));
    if (!live.some((s) => s.approved_by && !ids.has(s.approved_by))) return live;
    return (await M.api.get("/auth/sessions?ended=true")).items;
  }

  // The sign-in banner (§2.6.5): for a mail or a provider sign-in (§2.11.3), in every other
  // session, while the session it reports is not confirmed and it, or one it approved, is still
  // active, whether its alert is read or not, so that tidying the bell never removes it. A
  // provider sign-in reads "New sign-in with <provider>", a mail sign-in "by mail". End this
  // session ends those that are, asking nothing more, and follows the same rules as the list;
  // This was me only where allowed.
  // reading: the sessions read already (bannerSessions(), started before the view, tsk-qw08c8ds214g);
  // without it they are read now.
  async function banner(ctx, onChange, reading) {
    let sessions;
    try {
      sessions = await (reading || bannerSessions());
    } catch (err) {
      return null;
    }
    const cur = sessions.find((s) => s.current) || null;
    const shown = sessions.filter((s) => !s.current && ALERTED.includes(s.method) && !s.good_standing)
      .map((s) => ({ s, live: liveOf(sessions, s).filter((x) => !x.current) }))
      .filter(({ live }) => live.length);
    if (!shown.length) return null;
    const box = h("div", { class: "signin-banner", role: "region", "aria-label": M.t("sessions.banner.label") });
    const status = M.statusLine();
    const run = async (fn) => {
      status.busy("…");
      try {
        await fn();
      } catch (err) {
        status.fail(M.t("sessions.not_done"), said(err));
        return;
      }
      onChange();
    };
    shown.forEach(({ s, live }, i) => {
      const why = live.map((x) => cannotEnd(cur, x)).find(Boolean) || null;
      const through = live.filter((x) => x.id !== s.id);
      const facts = { device: device(s), ip: s.created ? s.created.ip : s.ip, when: formatTime(s.created_at) };
      append(box, h("div", { class: "flag" },
        h("p", null, s.method === "provider" ? M.t("sessions.banner.new_provider", Object.assign({ provider: methodOf(s) }, facts))
          : M.t("sessions.banner.new", facts),
          s.ended_at ? [" ", M.t("sessions.banner.ended_but", { devices: M.fmt.list(through.map(device)) })]
            : through.length ? [" ", M.t("sessions.banner.approved", { devices: M.fmt.list(through.map(device)) })] : null),
        h("button", { type: "button", class: "small", disabled: why ? true : null, "aria-describedby": why ? "banner-why-" + i : null,
          onclick: () => run(async () => { for (const x of live) await end(x); }) }, M.t("sessions.banner.end")), " ",
        mayConfirmSession(cur, s) ? h("button", { type: "button", class: "small", onclick: () => run(() => confirm(s)) }, M.t("sessions.this_was_me")) : null,
        why ? h("p", { class: "hint", id: "banner-why-" + i }, why) : null));
    });
    append(box, status.el);
    return box;
  }

  M.sessions = { section, banner, bannerSessions, said, mayConfirmSession, mayMark, markRead, current, device, methodOf, providerLabel };
})(window.Maity);
