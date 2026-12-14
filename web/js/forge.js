// Forge access (docs/api.md §11.4) on the account's Security (/account/security/forge), also at
// /settings/forge, where the hub sends the browser back after a GitHub App installation:
// the human's links of the instance's GitHub App and their own token, the
// grants every project they own reads its repository with. Starting a link
// and storing a token ask for the password or a code (§2.8.4); an unlink and
// a token's removal do not. A token is never shown, only whether one is set.
// On a project's settings, which grant reads its repository and the namespace
// owner's confirmation that lets their grants serve it.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatTime } = M.dom;

  // GitHub's own page for the installations: an unlink here does not uninstall (§11.4).
  const INSTALLATIONS = "https://github.com/settings/installations";

  // The reasons the hub's setup redirect names in ?error= (§11.4). An installation on a GitHub organisation links for one of its owners only
  // (tsk-2m5jbwemb21x): `not_organisation_admin` when GitHub reports the human as no owner,
  // `forge_unavailable` also when its owner check had no answer, which a missing Members
  // permission of the instance's App gives too (A2510).
  const BACK = {
    link_state: () => M.t("forge.back.link_state"),
    installation_not_yours: () => M.t("forge.back.installation_not_yours"),
    not_organisation_admin: () => M.t("forge.back.not_organisation_admin"),
    organisation_installation: () => M.t("forge.back.organisation_installation"),
    installation_linked: () => M.t("forge.back.installation_linked"),
    forge_app_missing: () => M.t("forge.back.forge_app_missing"),
    forge_unavailable: () => M.t("forge.back.forge_unavailable"),
  };
  const STATUS = {
    active: () => M.t("forge.status.active"),
    suspended: () => M.t("forge.status.suspended"),
    removed: () => M.t("forge.status.removed"),
    not_admin: () => M.t("forge.status.not_admin"),
    rejected: () => M.t("forge.status.rejected"),
  };
  // The hub's ?error= as words, kept across the redraw that drops it from the address.
  let carried = null;
  const statusOf = (s) => (Object.hasOwn(STATUS, s) ? STATUS[s]() : String(s || ""));

  function said(err) {
    const fields = M.dom.invalidFields(err);
    if (fields && fields.token === "classic_token") return { message: M.t("forge.token.classic") };
    if (fields && fields.token === "rejected") return { message: M.t("forge.token.rejected") };
    if (err.code === "secret_key_missing") return { message: M.t("forge.token.no_key") };
    if (err.code === "forge_app_missing") return { message: M.t("forge.back.forge_app_missing") };
    // A call of this page that GitHub did not answer (a token's check, the link's start): the plain
    // words, without the setup's hint for an organisation's installation.
    if (err.code === "forge_unavailable") return { message: M.t("forge.unavailable") };
    return err;
  }

  // An installation on a GitHub organisation serves only while GitHub reported the human who
  // linked it as an owner at a check less than 10 minutes old (§11.4). An active one that lists no
  // repositories either covers none or has no such check: the answer does not say which, so the
  // hint names both (A2546). It is said from the link's own fields: no read of its own, and
  // `checked_at` as the hub gave it.
  function orgHint(link) {
    if (!link.account || link.account.type !== "Organization") return null;
    if (link.status === "not_admin") return h("p", { class: "hint forge-org-hint" }, M.t("forge.org.not_admin"));
    if (link.status === "active" && !(link.repositories_shown || []).length) return h("p", { class: "hint forge-org-hint" }, M.t("forge.org.unchecked"));
    return null;
  }

  function linkItem(link, act) {
    const shown = link.repositories_shown || [];
    const login = link.account && link.account.login ? "@" + link.account.login : String(link.installation_id);
    return h("li", { class: "forge-link forge-" + link.status, "data-link": link.id },
      h("p", null, h("strong", null, login),
        link.account && link.account.type === "Organization" ? " · " + M.t("forge.link.organisation") : "",
        " · ", statusOf(link.status),
        " · ", link.repository_selection === "all" ? M.t("forge.link.all") : M.t("forge.link.selected"),
        link.linked_at ? " · " + M.t("forge.link.linked", { at: formatTime(link.linked_at) }) : "",
        link.checked_at ? " · " + M.t("forge.checked", { at: formatTime(link.checked_at) }) : ""),
      shown.length ? h("details", null, h("summary", null, M.t("forge.link.repositories", { count: shown.length })),
        h("ul", { class: "forge-repos" }, shown.map((r) => h("li", { class: "mono" }, r)))) : null,
      orgHint(link),
      h("button", { type: "button", onclick: () => act(M.t("forge.unlink.busy"), M.t("forge.unlink.done"),
        () => M.api.del("/me/forge/github/links/" + encodeURIComponent(link.id))) }, M.t("forge.unlink")),
      h("p", { class: "hint" }, M.tn("forge.unlink.hint", { link: h("a", { href: INSTALLATIONS, target: "_blank", rel: "noopener" }, M.t("forge.unlink.github")) })));
  }

  async function section(ctx) {
    if (ctx.me.kind !== "human") return null;
    const heading = h("h3", { id: "forge-heading", tabindex: "-1" }, M.t("forge.title"));
    const ask = h("div", { class: "step-up-slot" });
    ask.hidden = true;
    const status = M.statusLine();
    const body = h("div");
    const box = h("section", { class: "forge-access", "aria-labelledby": "forge-heading" },
      heading, h("p", { class: "muted" }, M.t("forge.intro")), status.el, ask, body);
    // Back from the forge (§11.4): the reason in words, then the address
    // without it; dropping the query draws the page again, which says it. A reason the page has no
    // words for gets a general sentence of the page's own (tsk-4t267a0r0272).
    const where = M.route.current();
    const back = where.query.get("error");
    let note = carried || (back ? { error: Object.hasOwn(BACK, back) ? BACK[back]() : M.t("forge.back.unknown") } : null);
    carried = null;
    if ((where.path === "/settings/forge" || where.path === "/account/security/forge") && back) { carried = note; M.route.go(where.path, { replace: true }); }

    async function act(busy, done, call) {
      status.busy(busy + "…");
      try {
        await call();
      } catch (err) {
        if (err.code === "cancelled") { status.done(); return; }
        status.fail((reason) => M.t("forge.failed", { what: busy, reason }), said(err));
        return;
      }
      note = { ok: done };
      await load();
    }

    async function load() {
      let state;
      try {
        state = await M.api.get("/me/forge");
      } catch (err) {
        status.fail(M.t("forge.unread"), err);
        return;
      }
      status.done();
      const links = state.links || [];
      const own = state.token || { configured: false };
      const linkButton = h("button", { type: "button" }, M.t("forge.link"));
      linkButton.addEventListener("click", async () => {
        linkButton.disabled = true;
        status.busy(M.t("forge.link.busy"));
        try {
          const answer = await M.stepUp.run(() => M.api.post("/me/forge/github/link", {}), ask, M.t("forge.link.what"));
          const url = M.dom.safeUrl(answer.url);
          if (!url || !/^https:\/\//.test(url)) throw new M.api.ApiError(M.t("forge.link.bad_url"), 0, "/me/forge/github/link", "bad_url");
          window.location.assign(url);
        } catch (err) {
          linkButton.disabled = false;
          if (err.code === "cancelled") status.done();
          else status.fail((reason) => M.t("forge.failed", { what: M.t("forge.link.busy"), reason }), said(err));
        }
      });
      const tokenId = "forge-token";
      // new-password: a browser's password manager would otherwise offer to keep the token as this site's password.
      const token = h("input", { id: tokenId, type: "password", autocomplete: "new-password", spellcheck: "false", "aria-describedby": tokenId + "-hint " + tokenId + "-error" });
      const tokenError = h("p", { class: "field-error", id: tokenId + "-error", role: "alert" });
      const tokenForm = h("form", {
        class: "inline-form forge-token-form",
        onsubmit: async (e) => {
          e.preventDefault();
          tokenError.textContent = "";
          const value = token.value.trim();
          if (!value) { token.focus(); return; }
          status.busy(M.t("forge.token.busy") + "…");
          try {
            await M.stepUp.run(() => M.api.put("/me/forge/github/token", { token: value }), ask, M.t("forge.token.what"));
          } catch (err) {
            if (err.code === "cancelled") { status.done(); return; }
            const fields = M.dom.invalidFields(err);
            if (fields && fields.token) {
              status.done();
              tokenError.textContent = said(err).message;
              token.setAttribute("aria-invalid", "true");
              token.focus();
              return;
            }
            status.fail((reason) => M.t("forge.failed", { what: M.t("forge.token.busy"), reason }), said(err));
            return;
          }
          token.value = "";
          note = { ok: M.t("forge.token.done") };
          await load();
        },
      }, h("label", { for: tokenId }, own.configured ? M.t("forge.token.replace") : M.t("forge.token.label")), token,
      h("button", { type: "submit" }, own.configured ? M.t("forge.token.replace_button") : M.t("forge.token.save")),
      h("p", { class: "hint", id: tokenId + "-hint" }, M.t("forge.token.hint")), tokenError);
      append(clear(body),
        note && note.ok ? h("p", { class: "ok", role: "status" }, note.ok) : null,
        note && note.error ? h("p", { class: "error", role: "alert" }, note.error) : null,
        h("h4", null, M.t("forge.app.title")),
        state.app_configured
          ? [h("p", { class: "hint" }, M.t("forge.app.hint")),
            links.length ? h("ul", { class: "forge-links" }, links.map((l) => linkItem(l, act))) : h("p", { class: "muted" }, M.t("forge.app.none")),
            linkButton]
          : h("p", { class: "muted" }, M.t("forge.app.missing")),
        h("h4", null, M.t("forge.token.title")),
        own.configured
          ? h("p", { class: "forge-token-state" }, own.login ? M.t("forge.token.set_for", { login: "@" + own.login }) : M.t("forge.token.set"), " · ", statusOf(own.status),
            own.checked_at ? " · " + M.t("forge.checked", { at: formatTime(own.checked_at) }) : "", " ",
            h("button", { type: "button", onclick: () => act(M.t("forge.token.remove.busy"), M.t("forge.token.remove.done"),
              () => M.api.del("/me/forge/github/token")) }, M.t("forge.token.remove")))
          : h("p", { class: "muted" }, M.t("forge.token.none")),
        tokenForm);
      note = null;
    }
    await load();
    return { el: box, heading };
  }

  // A GitLab project's token (§17.4.1): a project access token of the project's own repository,
  // role Reporter or higher, scope read_api alone, set by the namespace owner (for an
  // organisation's project one of its owners) after the second factor, removed by them or any
  // human with project:admin without one. It is never shown, only what GitLab said of it.
  const WARN_DAYS = 14;
  const DAY_MS = 86400000;
  // details.role of a token below Reporter, by the fixed names the hub sends (forge_project_tokens.ROLES).
  const GITLAB_ROLE = {
    no_access: () => M.t("forge.gitlab.role.no_access"),
    minimal_access: () => M.t("forge.gitlab.role.minimal_access"),
    guest: () => M.t("forge.gitlab.role.guest"),
    planner: () => M.t("forge.gitlab.role.planner"),
  };
  const roleOf = (role) => (Object.hasOwn(GITLAB_ROLE, role) ? GITLAB_ROLE[role]() : M.t("forge.gitlab.role.unknown"));
  // A refusal of PUT …/forge/token in words; `field` true for one said at the token's field.
  function gitlabSaid(err) {
    const fields = M.dom.invalidFields(err);
    const token = fields && fields.token;
    if (token === "malformed") return { field: true, message: M.t("forge.gitlab.malformed") };
    if (token === "rejected" && err.details && err.details.role) return { field: true, message: M.t("forge.gitlab.role_low", { role: roleOf(err.details.role) }) };
    if (token === "rejected") return { field: true, message: M.t("forge.gitlab.rejected") };
    if (token === "too_broad") return { field: true, message: M.t("forge.gitlab.too_broad") };
    if (token === "not_a_project_token") return { field: true, message: M.t("forge.gitlab.not_a_project_token") };
    const reason = err.details && err.details.reason;
    if (err.code === "conflict" && reason === "repository_changed") {
      return { message: err.details.url ? M.t("forge.gitlab.repository_changed", { url: String(err.details.url) }) : M.t("forge.gitlab.repository_gone") };
    }
    if (err.code === "probe_not_configured" && reason === "host_not_listed") return { message: M.t("forge.gitlab.host_not_listed") };
    if (err.code === "probe_not_configured" && reason === "forge_not_gitlab") return { message: M.t("forge.gitlab.forge_not_gitlab") };
    if (err.code === "probe_not_configured" && reason === "repository_moved") return { message: M.t("forge.gitlab.repository_moved") };
    if (err.code === "secret_key_missing") return { message: M.t("forge.token.no_key") };
    if (err.code === "forge_unavailable") return { message: M.t("forge.gitlab.unavailable") };
    return err;
  }
  // GitLab's expiry date (a day, YYYY-MM-DD) in the reader's words, read as the UTC day it names.
  const expiryDay = (day) => M.fmt.when(day + "T00:00:00Z", { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });
  // The warning from 14 days before the expiry date, and after it: the date is GitLab's, only shown;
  // whether the token has expired is GitLab's answer at the next read (§17.4.1).
  function expiryWarning(day) {
    const at = Date.parse(day + "T00:00:00Z");
    if (Number.isNaN(at)) return null;
    const left = Math.ceil((at - Date.now()) / DAY_MS);
    if (left > WARN_DAYS) return null;
    return h("p", { class: "flag gitlab-token-expiry", role: "status" }, left > 0
      ? M.t("forge.gitlab.expires_soon", { date: expiryDay(day), count: left })
      : M.t("forge.gitlab.expiry_passed", { date: expiryDay(day) }));
  }

  function gitlabTokenPart(ctx, namespaceOwner, ofOrg) {
    const repo = ctx.project.repository;
    const path = ctx.base + "/forge/token";
    const ask = h("div", { class: "step-up-slot" });
    ask.hidden = true;
    const status = M.statusLine();
    const body = h("div");
    const box = h("section", { class: "gitlab-token", "aria-labelledby": "gitlab-token-title" },
      h("h3", { id: "gitlab-token-title" }, M.t("forge.gitlab.title")),
      h("p", { class: "hint" }, M.t("forge.gitlab.intro")),
      h("p", { class: "hint" }, M.t("forge.gitlab.project_tokens_only")),
      h("p", { class: "hint gitlab-reads" }, M.t("forge.gitlab.reads")),
      body, ask, status.el);
    let note = null;
    async function load() {
      let t;
      try {
        t = await M.api.get(path);
      } catch (err) {
        status.fail(M.t("forge.gitlab.unread"), err);
        return;
      }
      status.done();
      const tokenId = "gitlab-token";
      // new-password: a browser's password manager would otherwise offer to keep the token as this site's password.
      const token = h("input", { id: tokenId, type: "password", autocomplete: "new-password", spellcheck: "false", "aria-describedby": tokenId + "-hint " + tokenId + "-error" });
      const tokenError = h("p", { class: "field-error", id: tokenId + "-error", role: "alert" });
      const submit = h("button", { type: "submit" }, t.configured ? M.t("forge.token.replace_button") : M.t("forge.token.save"));
      const form = !namespaceOwner ? null : h("form", {
        class: "inline-form gitlab-token-form",
        onsubmit: async (e) => {
          e.preventDefault();
          tokenError.textContent = "";
          token.removeAttribute("aria-invalid");
          const value = token.value.trim();
          if (!value) { token.focus(); return; }
          submit.disabled = true;
          status.busy(M.t("forge.token.busy") + "…");
          try {
            // The repository URL shown on this page: the hub checks the token for it alone (§17.4.1).
            await M.stepUp.run(() => M.api.put(path, { token: value, url: repo.url }), ask, M.t("forge.gitlab.what"));
          } catch (err) {
            submit.disabled = false;
            if (err.code === "cancelled") { status.done(); return; }
            const said = gitlabSaid(err);
            if (said.field) {
              status.done();
              tokenError.textContent = said.message;
              token.setAttribute("aria-invalid", "true");
              token.focus();
              return;
            }
            status.fail((reason) => M.t("forge.failed", { what: M.t("forge.token.busy"), reason }), said);
            return;
          }
          token.value = "";
          note = M.t("forge.token.done");
          await load();
        },
      }, h("label", { for: tokenId }, t.configured ? M.t("forge.gitlab.replace") : M.t("forge.gitlab.label")), token, submit,
      h("p", { class: "hint", id: tokenId + "-hint" }, M.t("forge.gitlab.hint", { url: repo.url })), tokenError);
      const remove = t.configured ? h("button", { type: "button", onclick: async (e) => {
        e.target.disabled = true;
        status.busy(M.t("forge.token.remove.busy") + "…");
        try {
          await M.api.del(path);
        } catch (err) {
          e.target.disabled = false;
          status.fail((reason) => M.t("forge.failed", { what: M.t("forge.token.remove.busy"), reason }), err);
          return;
        }
        note = M.t("forge.token.remove.done");
        await load();
      } }, M.t("forge.token.remove")) : null;
      const by = t.set_by && t.set_by.handle ? "@" + t.set_by.handle : "";
      append(clear(body),
        note ? h("p", { class: "ok", role: "status" }, note) : null,
        t.configured
          ? [h("dl", { class: "facts gitlab-token-state" },
            h("dt", null, M.t("forge.gitlab.state")), h("dd", null, M.t("forge.gitlab.set", { handle: by, when: formatTime(t.set_at) })),
            h("dt", null, M.t("forge.gitlab.checked_for")), h("dd", { class: "mono" }, String(t.url || "")),
            h("dt", null, M.t("forge.gitlab.scopes")), h("dd", { class: "mono" }, (t.scopes || []).join(", ")),
            h("dt", null, M.t("forge.gitlab.expires")), h("dd", null, t.expires_at ? expiryDay(t.expires_at) : M.t("forge.gitlab.no_expiry")),
            h("dt", null, M.t("forge.gitlab.last_result")), h("dd", null, t.last_result === "rejected" ? M.t("forge.gitlab.last.rejected")
              : t.last_result === "ok" ? M.t("forge.gitlab.last.ok") : M.t("forge.gitlab.last.none"))),
          t.expires_at ? expiryWarning(t.expires_at) : null,
          remove]
          : h("p", { class: "muted" }, M.t("forge.gitlab.none")),
        form || h("p", { class: "muted" }, ofOrg ? M.t("forge.gitlab.org_owner_only") : M.t("forge.gitlab.owner_only")));
      note = null;
    }
    load();
    return box;
  }

  // A project's repository as the hub reads it (§6.1, §11.4): with which
  // grant, and whether the namespace owner confirmed it for their grants.
  const VIA = {
    app: () => M.t("forge.via.app"),
    owner_token: () => M.t("forge.via.owner_token"),
    instance: () => M.t("forge.via.instance"),
  };
  // save: the Settings panel's (js/app.js), for the offer to turn the page on.
  function repositoryPart(ctx, save) {
    const repo = ctx.project.repository;
    if (!repo || !repo.url) return null;
    const ask = h("div", { class: "step-up-slot" });
    ask.hidden = true;
    const status = M.statusLine();
    const by = repo.confirmed_by;
    // Only the namespace owner confirms — for an organisation's project any of
    // its owners (§11.4, §6.26) — as js/project-names.js decides a transfer.
    const self = (ctx.members || []).find((m) => m.id === ctx.me.id);
    const ofOrg = !!(ctx.project.owner && /^org-/.test(ctx.project.owner.id));
    const namespaceOwner = !!ctx.project.owner && (ofOrg ? !!(self && self.org_owner) : ctx.project.owner.id === ctx.me.id);
    // Confirmed already: by me, or for a human's project, nothing to offer; another
    // owner of the organisation may confirm with their own grants instead (§11.4).
    const settled = repo.owner_confirmed && (!ofOrg || (by && by.id === ctx.me.id));
    const confirm = settled || !namespaceOwner || ctx.me.kind !== "human" ? null : h("button", {
      type: "button",
      onclick: async (e) => {
        e.target.disabled = true;
        status.busy(M.t("forge.confirm.busy") + "…");
        try {
          await M.stepUp.run(() => M.api.post(ctx.base + "/repository/confirm", { url: repo.url }), ask, M.t("forge.confirm.what"));
        } catch (err) {
          e.target.disabled = false;
          if (err.code === "cancelled") { status.done(); return; }
          if (err.code === "conflict" && err.details && err.details.reason === "repository_changed") {
            status.fail((reason) => M.t("forge.failed", { what: M.t("forge.confirm.busy"), reason }), { message: M.t("forge.confirm.changed", { url: String(err.details.url || "") }) });
            return;
          }
          status.fail((reason) => M.t("forge.failed", { what: M.t("forge.confirm.busy"), reason }), err);
          return;
        }
        ctx.refresh();
      },
    }, M.t("forge.confirm"));
    // Once the repository is confirmed, the namespace owner is offered the public page with one
    // click (req-6jht73f66j1g, the maintainer's decision): an offer, never switched on by itself,
    // and only where the page would be served (not archived, no moderation hold, §16.8). Only a
    // human may change it (the hub answers an agent humans_only).
    const p = ctx.project;
    const offer = save && repo.owner_confirmed && namespaceOwner && ctx.me.kind === "human"
      && p.public_page !== "on" && p.state !== "archived" && !p.moderation
      ? h("div", { class: "forge-public-offer" },
        h("p", null, M.t("forge.public_offer")),
        h("button", {
          type: "button",
          onclick: (e) => {
            e.target.disabled = true;
            save({ public_page: "on" }, { saved: M.t("public_page.saved"), notSaved: M.t("public_page.not_saved") })
              .finally(() => { e.target.disabled = false; });
          },
        }, M.t("forge.public_offer.button")))
      : null;
    // A GitLab repository (§17.4.1): its grant is the project token here, not the account's
    // Forge access; the token's GET is a human's, so an admin agent sees the line alone.
    const gitlab = repo.forge === "gitlab";
    return h("div", { class: "forge-repository" },
      h("p", null, repo.probe_via && Object.hasOwn(VIA, repo.probe_via) ? VIA[repo.probe_via]()
        : gitlab ? M.t("forge.gitlab.via.none") : M.t("forge.via.none")),
      h("p", { class: repo.owner_confirmed ? "muted" : "hint" }, repo.owner_confirmed
        ? M.t("forge.confirmed", { handle: by && by.handle ? "@" + by.handle : "" })
        : M.t("forge.unconfirmed")),
      confirm, ask, status.el, offer,
      gitlab
        ? (ctx.me.kind === "human" ? gitlabTokenPart(ctx, namespaceOwner, ofOrg) : null)
        : h("p", { class: "hint" }, M.tn("forge.settings_hint", { link: h("a", { href: "/account/security/forge" }, M.t("forge.settings_link")) })));
  }

  M.forge = { section, repositoryPart, expiryWarning };
})(window.Maity);
