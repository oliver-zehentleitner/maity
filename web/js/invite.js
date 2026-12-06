// How a person comes into a project (docs/api.md §3.4): the invitation
// page /invite/<token>, and the invitations panel a human with members:admin
// issues and revokes them in, which /invite draws per project (js/invitations.js).
// Registration is js/register.js.
// The invitation page is the first a new person sees: who invites them to
// what, then the way in that this instance offers.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatTime } = M.dom;

  // The bar of a page without a project: the lockup and the theme.
  function bar(header, extra) {
    append(clear(header), h("div", { class: "bar" }, M.brandTitle ? M.brandTitle() : null,
      M.api.source === "fixtures" ? h("span", { class: "source" }, M.t("header.fixtures")) : null, extra || null,
      M.themeMenu ? M.themeMenu() : null));
  }

  // The project's logo only from this hub's own path (the hub names it with its public URL).
  function ownLogo(url) {
    if (typeof url !== "string") return null;
    const origin = window.location && window.location.origin && window.location.origin !== "null" ? window.location.origin : "";
    const path = origin && url.startsWith(origin + "/") ? url.slice(origin.length) : url;
    // The same rule as h()'s, so an address it would refuse leaves the mark instead of breaking the page.
    return /\/logo(\?|$)/.test(path) && M.dom.isOwnImage(path) ? path : null;
  }

  async function signedIn() {
    try { await M.api.get("/auth/session"); } catch (err) { if (err.status === 401) return null; throw err; }
    return (await M.api.get("/me")).member;
  }

  // ---- the invitation page ------------------------------------------------

  // The token is in this page's path: no link or request on it may send that path on in a
  // Referer (docs/api.md §16.13). The app shell has no header for it, so the page sets
  // the policy itself, once; it stays for the tab, where it costs nothing.
  function noReferrer() {
    if (!document.head || !document.head.querySelectorAll) return;
    if (Array.from(document.head.querySelectorAll("meta")).some((m) => m.getAttribute("name") === "referrer")) return;
    const meta = document.createElement("meta");
    meta.setAttribute("name", "referrer");
    meta.setAttribute("content", "no-referrer");
    document.head.appendChild(meta);
  }

  async function page(main, header, token) {
    noReferrer();
    bar(header);
    document.title = M.t("invite.page_title") + " · Maity";
    // One centred card, as sign-in and register (the designer's pass part 2):
    // the three pages are one door.
    const box = h("article", { class: "invite door" });
    append(clear(main), box);
    let inv;
    try {
      inv = await M.api.get("/invitations/" + encodeURIComponent(token));
    } catch (err) {
      // Unknown, used, expired or revoked: one answer, never which (§3.4).
      append(box, h("span", { class: "door-mark", "aria-hidden": "true" }, "✉"),
        h("h2", null, M.t("invite.unusable")),
        h("p", null, err.status === 404 ? M.t("invite.unusable.hint") : M.t("invite.read_failed", { reason: err.message || M.t("invite.an_error") })),
        h("p", null, h("a", { href: "/login" }, M.t("invite.sign_in"))));
      return;
    }
    const role = M.trust.words(inv);
    // Names a person typed sit in <bdi>, so a right-to-left run or a stray mark in one never
    // turns the sentence around it; the inviter by handle too, which a display name cannot
    // imitate (docs/api.md §1.7.1, §3.4).
    const projectName = () => h("bdi", { class: "invite-name" }, inv.project.name);
    const inviter = () => h("span", { class: "invite-by" }, h("bdi", null, inv.invited_by.display_name),
      inv.invited_by.handle ? " (@" + inv.invited_by.handle + ")" : null);
    const here = "/invite/" + encodeURIComponent(token);
    document.title = M.t("invite.join_title", { project: inv.project.name }) + " · Maity";
    append(box,
      h("div", { class: "invite-project" },
        ownLogo(inv.project.logo_url) ? h("img", { class: "invite-logo", src: ownLogo(inv.project.logo_url), alt: "", width: "48", height: "48" })
          : M.projectMark ? M.projectMark(inv.project.full_name || inv.project.name, inv.project.name, null, "invite-logo") : null,
        h("h2", null, M.tn("invite.join_heading", { project: projectName() }))),
      h("p", { class: "invite-lead" }, M.tn("invite.lead", { who: inviter(), project: projectName(), role: h("strong", null, role) })),
      inv.note ? [h("blockquote", { class: "invite-note" }, h("p", { dir: "auto" }, inv.note)),
        h("p", { class: "muted invite-note-by" }, "— ", inviter())] : null,
      h("p", { class: "muted" }, inv.address_bound ? M.t("invite.valid_until.bound", { when: formatTime(inv.expires_at) }) : M.t("invite.valid_until", { when: formatTime(inv.expires_at) })));
    const ways = h("div", { class: "invite-ways" });
    append(box, ways);
    let me = null;
    try { me = await signedIn(); } catch (err) { append(ways, h("p", { class: "send-status failed" }, M.t("invite.session_failed", { reason: err.message }))); return; }
    if (!me) {
      append(ways,
        h("a", { class: "button primary door-action", href: M.route.withNext("/login", here) }, M.t("invite.sign_in_to_accept")),
        inv.registration === "sign_in_or_register"
          ? h("p", { class: "door-alt" }, M.tn("invite.register", { create: h("a", { href: M.route.withNext("/register", here) }, M.t("invite.register.link")) }))
          : h("p", { class: "muted" }, M.tn("invite.no_registration", { who: inviter() })));
      return;
    }
    // An account that waits for approval accepts nothing yet (§2.7.5, §3.4).
    if (me.account_status === "pending") {
      append(ways, h("p", null, M.t("invite.pending")));
      return;
    }
    // Signed in: one button, the hub's refusal in its own words (§3.4).
    const status = M.statusLine();
    status.el.setAttribute("tabindex", "-1");
    const accept = h("button", { type: "button", class: "primary door-action" }, M.t("invite.accept", { project: inv.project.name, name: me.display_name }));
    accept.addEventListener("click", async () => {
      accept.disabled = true;
      status.busy(M.t("invite.joining"));
      try {
        await M.api.post("/invitations/" + encodeURIComponent(token) + "/accept", {});
      } catch (err) {
        accept.disabled = false;
        if (!M.acceptStanding(status, M.t("invite.not_joined"), err)) {
          status.fail(M.t("invite.not_joined"), { message: refusal(err) ? M.t("invite.refusal", { reason: err.message, code: refusal(err) }) : err.message });
        }
        status.el.focus();
        return;
      }
      status.done();
      clear(ways);
      append(ways, h("p", { class: "ok" }, M.t("invite.joined", { project: inv.project.name })),
        h("p", null, h("a", { class: "button primary", href: "/" + M.api.projectPath(inv.project.full_name) + "/inbox" }, M.t("invite.open", { project: inv.project.name }))));
      const open = ways.querySelector("a");
      if (open) open.focus();
    });
    // Who is signed in, as a small row, with a way out when it is someone else.
    append(ways, h("p", { class: "door-who" }, M.avatar ? M.avatar(me, 24) : null,
      h("span", { class: "muted" }, M.t("invite.signed_in_as", { name: me.display_name }), " · @" + me.handle),
      M.logout ? h("button", { type: "button", class: "link-button", onclick: () => M.logout(here) }, M.t("invite.not_you")) : null), accept, status.el);
  }

  // An accept refused to a session not in good standing (§2.6.5): by link here, by `go` on an
  // invitation by handle or an organisation's in the inbox (§3.4, §6.26). Said as the way to
  // finish signing in, the session list one click away; false for any other refusal.
  M.acceptStanding = (status, failed, err) => {
    if (!(err && err.code === "forbidden" && err.details && err.details.reason === "not_in_good_standing")) return false;
    status.fail(failed, { message: "" });
    append(status.el, M.tn("invite.not_in_good_standing", {
      sessions: h("a", { href: "/account/security/sessions" }, M.t("invite.not_in_good_standing.sessions")) }));
    return true;
  };

  // The reason a refusal names, beside the hub's words.
  function refusal(err) {
    const d = err.details || {};
    return (d.fields && d.fields.token) || d.reason || (err.code !== "forbidden" && err.code !== "invalid" ? err.code : null);
  }

  // ---- /invite: inviting a person -----------------------------------------

  const TTLS = [[3600, () => M.t("invite.ttl.hour")], [86400, () => M.t("invite.ttl.day")], [3 * 86400, () => M.t("invite.ttl.days3")], [7 * 86400, () => M.t("invite.ttl.week")]];
  // An invitation's state in words; the class keeps the hub's value.
  const STATE_WORDS = {
    open: () => M.t("invite.state.open"), used: () => M.t("invite.state.used"), revoked: () => M.t("invite.state.revoked"),
    voided: () => M.t("invite.state.voided"), declined: () => M.t("invite.state.declined"), expired: () => M.t("invite.state.expired"),
  };
  function stateOf(x) {
    if (x.used_at) return "used";
    if (x.revoked_at) return "revoked";
    if (x.voided_at) return "voided";
    if (x.declined_at) return "declined"; // an invitation by handle the person said no to (§3.4)
    if (Date.parse(x.expires_at) <= M.api.now()) return "expired";
    return "open";
  }

  // The hub's refusals of a handle (§3.4 `details.fields.handle`), in words.
  const HANDLE_REFUSALS = {
    format: () => M.t("invite.handle.format"), unknown: () => M.t("invite.handle.unknown"),
    not_a_person: () => M.t("invite.handle.not_a_person"), member: () => M.t("invite.handle.member"),
    invited: () => M.t("invite.handle.invited"), with_address: () => M.t("invite.handle.with_address"),
  };
  function refused(fields) {
    return Object.entries(fields).map(([f, r]) => (f === "via" && r === "no_join_host" ? M.t("invite.no_join_host")
      : f === "handle" && Object.hasOwn(HANDLE_REFUSALS, r) ? HANDLE_REFUSALS[r]() : f + ": " + r)).join("; ");
  }

  // A join URL's host, as the person sees it in the link ("join.maity.team").
  const hostOf = (url) => { try { return new URL(url).host; } catch (err) { return String(url); } };

  // For a human with members:admin; null otherwise. opts.heading: the
  // section's title instead of the usual one (the /invite page names the
  // project); opts.listOnly: the invitations without the form (another
  // project's on /invite); opts.changed(revokedId): an invitation was created or revoked here, so
  // another panel of the project that /invite keeps shows an old list; opts.issued(made): a
  // created link, which the page keeps and shows in the project's form it draws (showIssued).
  async function invitationsPanel(ctx, opts) {
    const o = opts || {};
    if (!ctx.canAdmin || ctx.me.kind !== "human") return null;
    const box = h("section", { class: "invitations", "aria-labelledby": "invitations-heading" });
    const listBox = h("div");
    // What a create made: an invitation sent by handle (sentBox), and the links made (links).
    const sentBox = h("div");
    const links = h("div", { class: "invite-links" });
    const issued = h("div", { class: "invite-issued" }, sentBox, links);
    const status = M.statusLine();
    status.el.setAttribute("tabindex", "-1");
    // Trust owner or admin, and the role proxy, only from an owner (owner_only, §2.3);
    // proxy only with trust admin (§3.4).
    const trusts = ctx.isOwner ? M.trust.TRUSTS : ["member", "guest"];
    const trust = h("select", { id: "invite-trust" }, trusts.map((r) => h("option", { value: r }, M.trust.trustWord(r))));
    trust.value = "member";
    const role = h("select", { id: "invite-role" });
    // The project's own roles follow the built-in ones, on any base (§2.3, §3.4).
    // Their read failing leaves the built-in ones; a page that keeps the form is told (o.failed),
    // so that the form drawn again asks for them anew.
    let own = M.trust.projectRoles(ctx, (list) => { own = list; roles(); }, o.listOnly ? null : () => { if (o.failed) o.failed(); });
    const roles = () => {
      const wanted = role.value || "coder";
      // No steward where the project has no memory provider (§2.3 "The steward").
      const offered = M.trust.offered(ctx, M.trust.ROLES.filter((r) => r !== "proxy" || (ctx.isOwner && trust.value === "admin"))).concat(own.map((x) => x.name));
      M.trust.fillRoles(role, offered, wanted, "coder", own);
    };
    const roleHelp = M.trust.roleHint(role);
    trust.addEventListener("change", roles);
    roles();
    // Before the invitation: whether the human who accepts it will read the project's
    // restricted texts (§6.1 "Every way into the set"), with the trust it offers.
    const ahead = M.restricted ? M.restricted.aheadLine() : null;
    const drawAhead = () => {
      if (!ahead) return;
      ahead.show(M.restricted.ahead(ctx, (members) => members.concat([{ id: "invite:new-member", kind: "human", trust: trust.value,
        display_name: M.t("invite.ahead.who"), handle: null, isolated: null }]), ["invite:new-member"], ["invite:new-member"]));
    };
    trust.addEventListener("change", drawAhead);
    drawAhead();
    // Whom (§3.4): a person's handle first, as people know it and need not give out their
    // address; else an email address the link is bound to and mailed to; else nobody, a
    // link for whoever holds it. A handle excludes the address, and an invitation by
    // handle has no link, so the address and the join host's link step back while it is set.
    const handle = h("input", { id: "invite-handle", type: "text", autocomplete: "off", spellcheck: "false", placeholder: M.t("invite.handle.placeholder") });
    const address = h("input", { id: "invite-address", type: "email", autocomplete: "off", placeholder: M.t("invite.address.placeholder") });
    const handleOf = () => handle.value.trim().replace(/^@/, "");
    const ttl = h("select", { id: "invite-ttl" }, TTLS.map(([v, l]) => h("option", { value: String(v) }, l())));
    ttl.value = "86400";
    const note = h("textarea", { id: "invite-note", rows: "2", maxlength: "1024", placeholder: M.t("invite.note.placeholder") });
    // The link on the join host (§3.4 `via`, §1.1): offered, on by default, only
    // where the hub names a join host (`join_url` of GET /auth/session): the
    // session the page has read already, asked again only where there is none.
    const session = M.api.session() || await M.api.get("/auth/session").catch(() => ({}));
    const joinHost = session.join_url ? hostOf(session.join_url) : null;
    const viaJoin = joinHost ? h("input", { type: "checkbox", id: "invite-via-join" }) : null;
    if (viaJoin) viaJoin.checked = true;
    const byHandle = () => {
      const named = handleOf() !== "";
      address.disabled = named;
      if (viaJoin) viaJoin.disabled = named;
    };
    handle.addEventListener("input", byHandle);
    const submit = h("button", { type: "submit" }, M.t("invite.create"));
    const form = h("form", {
      class: "invite-form inline-form",
      onsubmit: async (e) => {
        e.preventDefault();
        const body = { trust: trust.value, role: role.value, ttl_seconds: Number(ttl.value) };
        if (handleOf()) body.handle = handleOf();
        else if (address.value.trim()) body.address = address.value.trim();
        if (note.value.trim()) body.note = note.value.trim();
        if (viaJoin && !body.handle) body.via = viaJoin.checked ? "join" : "public";
        // The hub counts the note in UTF-8 bytes (§3.4, 1 KiB), not characters.
        if (body.note && encodeURIComponent(body.note).replace(/%[0-9A-F]{2}/g, "x").length > 1024) {
          status.fail(M.t("invite.not_created"), { message: M.t("invite.note.too_long") });
          note.focus();
          return;
        }
        // What was sent, field by field: the answer clears a field only while it still holds that;
        // whatever was typed there while the create was out stays.
        const sentAs = [handle, address, note].map((f) => [f, f.value]);
        submit.disabled = true;
        status.busy(M.t("invite.creating"));
        let made;
        try {
          made = await M.api.post(ctx.base + "/invitations", body);
        } catch (err) {
          submit.disabled = false;
          status.fail(M.t("invite.not_created"), err.details && err.details.fields ? { message: refused(err.details.fields) } : err);
          if (err.details && err.details.fields && err.details.fields.handle && inPage(handle) && focusFree(submit)) handle.focus();
          return;
        }
        submit.disabled = false;
        status.done();
        sentAs.forEach(([f, v]) => { if (f.value === v) f.value = ""; });
        byHandle();
        // A page that keeps forms keeps the links too (o.issued) and shows them in its form drawn.
        if (made.url) { clear(sentBox); if (o.issued) o.issued(made); else showLinks([made], true); } else sent(made);
        if (o.changed) o.changed();
        await list();
      },
    },
    h("label", { for: "invite-trust" }, M.t("invite.trust")), trust,
    h("label", { for: "invite-role" }, M.t("invite.role")), role, roleHelp,
    h("label", { for: "invite-handle" }, M.t("invite.handle")), handle, M.handles.explain("person", handle),
    h("label", { for: "invite-address" }, M.t("invite.address")), address,
    h("label", { for: "invite-ttl" }, M.t("invite.ttl")), ttl,
    h("label", { for: "invite-note" }, M.t("invite.note")), note,
    viaJoin ? h("label", { class: "check", for: "invite-via-join" }, viaJoin, " ", M.t("invite.via_join", { host: joinHost })) : null,
    viaJoin ? h("p", { class: "hint" }, M.t("invite.via_join.hint")) : null,
    ahead ? ahead.el : null,
    submit, status.el);

    // The link exists once, in this answer (§3.4): shown with a copy button
    // until the page is left; the list never shows it again. Each link made on the
    // page has its own block, the newest first: a second create does not hide the first.
    function showLinks(made, focus) {
      let first = null;
      append(clear(links), made.slice().reverse().map((x, i) => {
        const id = i ? "invite-url-" + String(x.id).replace(/[^a-z0-9]+/gi, "-") : "invite-url";
        const url = h("input", { id, readonly: true, value: x.url });
        url.value = x.url;
        const copy = h("button", { type: "button", onclick: async () => {
          try { await navigator.clipboard.writeText(x.url); copy.textContent = M.t("invite.copied"); } catch (err) { url.select(); copy.textContent = M.t("invite.copy_failed"); }
        } }, M.t("invite.copy"));
        const title = h("h3", { tabindex: "-1" }, M.t("invite.created"));
        if (!first) first = title;
        return h("div", { class: "invite-link", "data-invitation": x.id }, title,
          h("p", null, x.address ? M.t("invite.shown_once.mailed", { address: x.address }) : M.t("invite.shown_once")),
          h("label", { for: id }, M.t("invite.link")), h("div", { class: "invite-url-row" }, url, copy));
      }));
      if (focus && first) window.setTimeout(() => { if (links.contains(first) && inPage(first) && focusFree(submit)) first.focus(); }, 0);
    }

    // An invitation by handle has no link (§3.4): the person answers it in their inbox.
    function sent(made) {
      const who = made.invitee || { handle: made.handle, display_name: made.handle };
      const title = h("h3", { tabindex: "-1" }, M.t("invite.sent"));
      append(clear(sentBox), title, h("p", null, M.t("invite.sent.hint", { name: who.display_name, handle: "@" + who.handle })));
      window.setTimeout(() => { if (sentBox.contains(title) && inPage(title) && focusFree(submit)) title.focus(); }, 0);
    }

    // The panel's reads of its list may overlap (its own create or revoke, and the page asking it to
    // read again after a write elsewhere): only the newest one draws or reports a failure, so an
    // older answer settling last never puts back a list without the newer invitation, nor a failure
    // over a good list (which would drop a sound panel the page keeps).
    let listSeq = 0;
    async function list() {
      const seq = ++listSeq;
      let items;
      try {
        items = (await M.api.getAll(ctx.base + "/invitations")).items;
        if (seq !== listSeq) return;
      } catch (err) {
        if (seq !== listSeq) return;
        append(clear(listBox), h("p", { class: "send-status failed" }, M.t("invite.list_failed", { reason: err.message })));
        // The panel says it here; o.failed lets a page that keeps panels read this one again.
        if (o.failed) o.failed();
        return;
      }
      append(clear(listBox), items.length
        ? h("ul", { class: "invite-list" }, items.map((x) => {
          const state = stateOf(x);
          return h("li", { class: "invite-item invite-" + state, "data-invitation": x.id },
            h("span", { class: "invite-state" }, Object.hasOwn(STATE_WORDS, state) ? STATE_WORDS[state]() : state), " ",
            h("span", null, x.handle ? M.t("invite.for_handle", { what: M.trust.words(x), handle: "@" + x.handle })
              : x.address ? M.t("invite.for_address", { what: M.trust.words(x), address: x.address }) : M.t("invite.for_link", { what: M.trust.words(x) })),
            // Which link went out (§3.4), where the hub lists it.
            x.handle ? null : x.via === "join" && joinHost ? h("span", { class: "muted" }, " · ", M.t("invite.via", { host: joinHost }))
              : x.via === "public" && joinHost ? h("span", { class: "muted" }, " · ", M.t("invite.via_public")) : null,
            h("span", { class: "muted" }, " · ", M.t("invite.by", { who: ctx.nameOf(x.created_by) }), " · ",
              state === "open" ? M.t("invite.until", { when: formatTime(x.expires_at) }) : formatTime(x.used_at || x.revoked_at || x.voided_at || x.declined_at || x.expires_at)),
            state === "open" ? h("button", { type: "button", class: "small", "data-focus": "revoke:" + x.id, onclick: async (e) => {
              const b = e.target;
              b.disabled = true;
              try {
                await M.api.del(ctx.base + "/invitations/" + encodeURIComponent(x.id));
              } catch (err) {
                b.disabled = false;
                status.fail(M.t("invite.not_revoked"), err);
                return;
              }
              status.done();
              append(status.el, h("span", { class: "ok" }, M.t("invite.revoked")));
              if (o.changed) o.changed(x.id);
              await list();
              status.el.focus();
            } }, M.t("invite.revoke")) : null);
        }))
        : h("p", { class: "muted" }, M.t("invite.none")));
    }
    // Ids per project, so that several panels share a page.
    const headingId = "invitations-heading" + (o.heading ? "-" + ctx.slug.replace(/[^a-z0-9]+/gi, "-") : "");
    box.setAttribute("aria-labelledby", headingId);
    append(box, h("h3", { id: headingId }, o.heading || M.t("invite.title")),
      // Without the form its status line stands here: a revoke in the list says what happened.
      o.listOnly ? status.el : [h("p", { class: "muted" }, M.t("invite.hint")), form, issued],
      h("h4", null, M.t("invite.list")), listBox);
    await list();
    if (!o.listOnly) shows.set(box, { showLinks, list });
    return box;
  }
  // An answer that comes in while the person waits moves the focus to what it shows only where they
  // left it: on the control that sent (own), or nowhere (the page itself, or a control a redraw took
  // away). Focus they put elsewhere meanwhile, into the note being typed say, stays there.
  function focusFree(own) {
    const at = document.activeElement;
    return !at || at === document.body || at === own;
  }
  // Whether an element is in the page still: an answer settling after its panel or its view was left
  // focuses nothing there.
  const inPage = (el) => !!document.body && document.body.contains(el);
  // A form panel's way to show the links its project's forms were given on /invite, which keeps
  // them for the page; focus: one of them is new. relist: the form shown reads its list again in
  // place, so what is typed in it and the focus stay, after a write in another panel of its project.
  const shows = new WeakMap();
  const showIssued = (box, made, focus) => { const show = shows.get(box); if (show) show.showLinks(made, focus); };
  const relist = (box) => { const show = shows.get(box); if (show) show.list(); };

  M.invite = { page, invitationsPanel, showIssued, relist, stateOf, noReferrer };
})(window.Maity);
