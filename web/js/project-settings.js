// Project settings (§16.11, web/context/settings.md): the project's Settings view, in sub-tabs at
// settings and settings/<tab>, one's own at settings/mine, with the forms of every section. Moved
// out of js/app.js as it was (tsk-k1qt4bt2hpgf); the shell keeps the router, the header and the boot.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatTime, formatAgo } = M.dom;
  // What the moved code takes from the shell, which loads first and exports it (js/app.js): its
  // redraw, its status line, a project's address, the released day, the forges' names and the
  // project's own links.
  const { statusLine, projectLink, releasedDay, forgeName, OWN_LINKS } = M;
  const render = M.redraw;
  const FORGES = { gitlab: forgeName("gitlab"), bitbucket: forgeName("bitbucket") };

  // docs/api.md §6.1; moving to launch is the owner's go.
  const STATES = ["plan", "build", "review", "launch", "archived"];

  // ---- project state and absence ----------------------------------------

  // State (owner and admin, with a reason) and absence (owner only), as
  // PATCH /projects/{owner}/{slug}.
  // The hub's rule for a repository URL (§6.1), as the create view says it too.
  const forgeRule = () => M.t("settings.repo.forge_rule");
  Object.defineProperty(M, "FORGE_RULE", { get: forgeRule, configurable: true });
  // The hub's `details.hint` beside `not_a_repository_url` (§6.1, "A hint"): what to send
  // instead; without one, or with one this page does not know, the rule.
  const REPOSITORY_HINTS = {
    ssh_address: () => M.t("settings.repo.ssh_address"),
    page_address: () => M.t("settings.repo.page_address"),
  };
  const repositoryWords = (hint) => (typeof hint === "string" && Object.hasOwn(REPOSITORY_HINTS, hint) ? REPOSITORY_HINTS[hint]() : forgeRule());
  // The words for the hub's refusal of a repository URL, here and in js/new-project.js. The hub
  // alone judges the address (web/context/settings.md): no field keeps a copy of its rules.
  M.repositoryRefusal = (err) => repositoryWords(err && err.details && err.details.hint);

  // The repository (§6.1, project:admin, humans only): where the probe, the
  // Keep the Why dashboard and the runners' clones look. The hub judges the
  // address and the field says its answer. Changing or removing it asks first.
  function repositoryForm(ctx) {
    const current = ctx.project.repository && ctx.project.repository.url;
    const status = statusLine();
    const input = h("input", { type: "url", placeholder: "https://github.com/owner/name", autocomplete: "off", spellcheck: "false" });
    input.value = current || "";
    const repo = M.dom.field("repo-url", M.t("settings.repo.url"), input, M.t("settings.repo.hint"));
    const fail = repo.fail;
    return h("form", {
      class: "inline-form repository-form",
      novalidate: true,
      onsubmit: async (e) => {
        e.preventDefault();
        repo.clear();
        // Unchanged is decided on a trimmed value without one trailing slash, as the hub stores it
        // (§6.1 step 2); a changed one goes to the hub exactly as typed, which judges it (the hub
        // trims nothing either). Only an empty field removes the repository; one of spaces is sent.
        const typed = input.value;
        const same = typed.trim().replace(/([^/])\/$/, "$1");
        if (same === (current || "")) { status.ok(M.t("settings.repo.unchanged")); return; }
        const url = typed;
        if (current && !window.confirm(url
          ? M.t("settings.repo.confirm_change", { url })
          : M.t("settings.repo.confirm_remove"))) return;
        status.busy(M.t("settings.saving"));
        try {
          await M.api.patch(ctx.base, { repository: url ? { url } : null });
          render();
        } catch (err) {
          const fields = M.dom.invalidFields(err);
          const why = fields && (fields["repository.url"] || fields.repository);
          if (why) { status.done(); fail(why === "not_a_repository_url" ? M.repositoryRefusal(err) : String(why)); }
          else status.fail(M.t("settings.repo.not_saved"), err);
        }
      },
    },
    h("h2", { class: "panel-title", id: "repo-heading" }, M.t("settings.repo.title")),
    repo.nodes,
    h("button", { type: "submit" }, M.t("settings.repo.save")),
    status.el);
  }

  // The project's own links (§6.11), for project:admin: five fields, only
  // the changed ones sent (the hub merges by key, so another admin's change
  // to another link meanwhile stays), each refusal said at its field.
  function linksForm(ctx) {
    const current = ctx.project.links || {};
    const status = statusLine();
    const WORDS = { format: () => M.t("settings.links.format"), too_long: () => M.t("settings.links.too_long"), unknown: () => M.t("settings.links.unknown") };
    const fields = OWN_LINKS.map(([key, label]) => {
      const id = "link-" + key;
      const input = h("input", { id, type: "url", inputmode: "url", autocomplete: "off", spellcheck: "false", maxlength: "500",
        "aria-describedby": ["links-hint", id + "-error"].join(" ") });
      input.value = current[key] || "";
      const error = h("p", { class: "field-error", id: id + "-error", role: "alert" });
      return { key, input, error, nodes: [h("label", { for: id }, label()), input, error] };
    });
    return h("form", {
      class: "inline-form links-form",
      novalidate: true,
      onsubmit: async (e) => {
        e.preventDefault();
        fields.forEach((f) => { f.error.textContent = ""; f.input.removeAttribute("aria-invalid"); });
        const links = {};
        fields.forEach((f) => {
          const value = f.input.value.trim();
          if (value !== (current[f.key] || "")) links[f.key] = value || null;
        });
        if (!Object.keys(links).length) { status.ok(M.t("settings.links.unchanged")); return; }
        status.busy(M.t("settings.links.saving"));
        try {
          await M.api.patch(ctx.base, { links });
          settingsSaved = M.t("settings.links.saved");
          render();
        } catch (err) {
          const refused = M.dom.invalidFields(err);
          const hits = refused ? fields.filter((f) => refused["links." + f.key]) : [];
          if (!hits.length) { status.fail(M.t("settings.links.not_saved"), err); return; }
          status.done();
          hits.forEach((f) => {
            const why = refused["links." + f.key];
            f.error.textContent = Object.hasOwn(WORDS, why) ? WORDS[why]() : why;
            f.input.setAttribute("aria-invalid", "true");
          });
          hits[0].input.focus();
        }
      },
    },
    h("h2", { class: "panel-title" }, M.t("settings.links.title")),
    h("p", { class: "hint", id: "links-hint" }, M.t("settings.links.hint")),
    fields.map((f) => f.nodes),
    h("button", { type: "submit" }, M.t("settings.links.save")),
    status.el);
  }

  // The forge kind of the repository's host (§6.1, `settings.repository_forge`), for a human with
  // project:admin: a self-hosted forge whose address does not name it gets its pull request, commit
  // and file links. `{host, kind}` or null; it applies while it names the repository's host. Links
  // only: the hub reads nothing by it. The hub's refusals are said at their fields.
  const FORGE_KINDS = [
    ["", () => M.t("settings.forge_kind.none")],
    ["gitlab", () => FORGES.gitlab],
    ["gitea", () => M.t("settings.forge_kind.gitea")],
    ["bitbucket", () => FORGES.bitbucket],
  ];
  const FORGE_KIND_REASONS = {
    not_a_host: () => M.t("settings.forge_kind.not_a_host"),
    github_not_remapped: () => M.t("settings.forge_kind.github_not_remapped"),
    unknown_forge: () => M.t("settings.forge_kind.unknown_forge"),
  };
  function repositoryForgeForm(ctx, save) {
    const current = (ctx.project.settings || {}).repository_forge || null;
    const url = ctx.project.repository && ctx.project.repository.url;
    const repoHost = url ? (/^https:\/\/([^/]+)\//i.exec(url) || [])[1] || "" : "";
    const own = repoHost ? repoHost.toLowerCase() : "";
    const host = h("input", { id: "forge-kind-host", type: "text", inputmode: "url", autocomplete: "off", spellcheck: "false", maxlength: "253",
      "aria-describedby": ["forge-kind-hint", "forge-kind-host-error"].join(" ") });
    host.value = current ? current.host : own !== "github.com" ? own : "";
    const hostError = h("p", { class: "field-error", id: "forge-kind-host-error", role: "alert" });
    const kind = h("select", { id: "forge-kind-kind", "aria-describedby": "forge-kind-kind-error" },
      FORGE_KINDS.map(([value, label]) => h("option", { value, selected: value === (current ? current.kind : "") }, label())));
    kind.value = current ? current.kind : "";
    const kindError = h("p", { class: "field-error", id: "forge-kind-kind-error", role: "alert" });
    const fieldOf = { host: [host, hostError], kind: [kind, kindError] };
    const clearErrors = () => Object.values(fieldOf).forEach(([input, error]) => { error.textContent = ""; input.removeAttribute("aria-invalid"); });
    const markField = (key, reason) => {
      const [input, error] = fieldOf[key];
      error.textContent = Object.hasOwn(FORGE_KIND_REASONS, reason) ? FORGE_KIND_REASONS[reason]() : String(reason);
      input.setAttribute("aria-invalid", "true");
    };
    // A setting kept for another host does nothing now (§6.1): said, so nobody wonders about the links.
    const elsewhere = current && own && current.host !== own
      ? h("p", { class: "flag", id: "forge-kind-elsewhere" }, M.t("settings.forge_kind.other_host", { host: current.host })) : null;
    return h("form", {
      class: "inline-form repository-forge-form",
      novalidate: true,
      onsubmit: (e) => {
        e.preventDefault();
        clearErrors();
        const value = kind.value ? { host: host.value.trim().toLowerCase(), kind: kind.value } : null;
        if (value && !value.host) { markField("host", "not_a_host"); host.focus(); return; }
        save({ settings: { repository_forge: value } }, { saved: M.t("settings.forge_kind.saved"), notSaved: M.t("settings.forge_kind.not_saved") }, (err) => {
          const fields = M.dom.invalidFields(err) || {};
          const hits = Object.keys(fieldOf).filter((key) => fields["settings.repository_forge." + key]);
          hits.forEach((key) => markField(key, fields["settings.repository_forge." + key]));
          if (!hits.length && fields["settings.repository_forge"]) markField("host", fields["settings.repository_forge"]);
          const first = Object.values(fieldOf).find(([input]) => input.getAttribute("aria-invalid") === "true");
          if (first) first[0].focus();
          return !!first;
        });
      },
    },
    h("h2", { class: "panel-title" }, M.t("settings.forge_kind.title")),
    h("p", { class: "hint", id: "forge-kind-hint" }, M.t("settings.forge_kind.hint")),
    h("label", { for: "forge-kind-host" }, M.t("settings.forge_kind.host")), host, hostError,
    h("label", { for: "forge-kind-kind" }, M.t("settings.forge_kind.kind")), kind, kindError,
    elsewhere,
    h("button", { type: "submit" }, M.t("settings.forge_kind.save")));
  }

  // §8.5's blind removal: an owner or admin removes a reported message of a
  // closed group chat by its number, without reading it; the hub answers
  // {seq, redacted} only, never the message.
  function blindRemoveForm(ctx) {
    const status = statusLine();
    const seq = h("input", { id: "remove-seq", inputmode: "numeric", autocomplete: "off", "aria-describedby": "remove-seq-hint" });
    const reason = h("input", { id: "remove-reason", autocomplete: "off", placeholder: M.t("settings.remove.reason_placeholder") });
    return h("form", {
      class: "inline-form remove-reported",
      novalidate: true,
      onsubmit: async (e) => {
        e.preventDefault();
        const n = seq.value.trim();
        if (!/^\d+$/.test(n)) { status.fail(M.t("settings.remove.not_removed"), { message: M.t("settings.remove.bad_number") }); seq.focus(); return; }
        if (!reason.value.trim()) { status.fail(M.t("settings.remove.not_removed"), { message: M.t("settings.remove.reason_needed") }); reason.focus(); return; }
        if (!window.confirm(M.t("settings.remove.confirm", { n }))) return;
        status.busy(M.t("settings.remove.busy"));
        try {
          // expect: the hub removes only a message of a closed group chat, so
          // a mistyped number never takes out another event (§8.5, #206).
          await M.api.post(ctx.base + "/events/" + encodeURIComponent(n) + "/redact", { reason: reason.value.trim(), expect: "closed_chat_message" });
          seq.value = "";
          reason.value = "";
          status.ok(M.t("settings.remove.done", { n }));
        } catch (err) {
          const mismatch = (M.dom.invalidFields(err) || {}).expect === "mismatch";
          status.fail(M.t("settings.remove.not_removed"), mismatch || err.code === "not_found"
            ? { message: M.t("settings.remove.no_message", { n }) } : err);
        }
      },
    },
    h("h2", { class: "panel-title" }, M.t("settings.remove.title")),
    h("label", { for: "remove-seq" }, M.t("settings.remove.number")), seq,
    h("label", { for: "remove-reason" }, M.t("settings.reason")), reason,
    h("button", { type: "submit" }, M.t("settings.remove.button")),
    h("p", { class: "hint", id: "remove-seq-hint" }, M.t("settings.remove.hint")),
    status.el);
  }

  // One sentence per role the hub defines (web/context/rendering.md); a later one reads neutrally.
  const ONBOARDING_ROLES = {
    "coder": () => M.t("settings.onboarding.role.coder"),
    "reviewer": () => M.t("settings.onboarding.role.reviewer"),
    "tester": () => M.t("settings.onboarding.role.tester"),
    "designer": () => M.t("settings.onboarding.role.designer"),
    "writer": () => M.t("settings.onboarding.role.writer"),
    "marketing": () => M.t("settings.onboarding.role.marketing"),
    "ops": () => M.t("settings.onboarding.role.ops"),
    "proxy": () => M.t("settings.onboarding.role.proxy"),
    "manager": () => M.t("settings.onboarding.role.manager"),
    "red-team": () => M.t("settings.onboarding.role.red_team"),
    "blue-team": () => M.t("settings.onboarding.role.blue_team"),
    "purple-team": () => M.t("settings.onboarding.role.purple_team"),
    "expert": () => M.t("settings.onboarding.role.expert"),
    "steward": () => M.t("settings.onboarding.role.steward"),
  };
  function onboardingForm(ctx) {
    const current = ctx.project.settings.onboarding || { check_in_with: "coordinator" };
    const status = statusLine();
    const briefing = h("textarea", { id: "onboarding-briefing", rows: "6", "aria-describedby": "onboarding-hint" }, current.briefing || "");
    // §6.1: trust:owner, trust:admin or a role, the project's own ones after the built-in ones
    // with their base (§2.3 "Project roles"); never a guest (§2.3). The choices are drawn again
    // when the own roles arrive, keeping what is chosen: a stored own role reads as unavailable
    // only until then, and still does where the project no longer has it.
    const choicesOf = (own) => {
      const choices = [{ value: "", label: M.t("settings.onboarding.no_check_in") }, { value: "coordinator", label: M.t("settings.onboarding.coordinator") }]
        .concat([{ value: "trust:owner", label: M.t("settings.onboarding.trust_owner") }, { value: "trust:admin", label: M.t("settings.onboarding.trust_admin") }])
        .concat(M.trust.ROLES.map((role) => ({ value: "role:" + role, label: Object.hasOwn(ONBOARDING_ROLES, role) ? ONBOARDING_ROLES[role]() : M.t("settings.onboarding.role", { role: M.trust.roleLabel(role) }) })))
        .concat(own.map((x) => ({ value: "role:" + x.name, label: M.t("settings.onboarding.role", { role: M.trust.roleLabel(x.name, own) }), help: M.trust.roleHelp(x.name, own) })))
        .concat(ctx.members.filter((m) => !m.removed_at && !M.trust.guest(m)).map((m) => ({ value: m.id, label: m.kind === "human" ? M.t("settings.onboarding.member_human", { handle: M.dom.handleOf(ctx, m) }) : M.t("settings.onboarding.member_agent", { handle: M.dom.handleOf(ctx, m) }) })));
      if (current.check_in_with && !choices.some((c) => c.value === current.check_in_with)) {
        choices.push({ value: current.check_in_with, label: M.t("settings.onboarding.unavailable", { id: current.check_in_with }) });
      }
      return choices;
    };
    const target = h("select", { id: "onboarding-target" });
    const fillTarget = (own, wanted) => {
      const choices = choicesOf(own);
      const chosen = choices.some((c) => c.value === wanted) ? wanted : current.check_in_with || "";
      append(clear(target), choices.map((c) => h("option", { value: c.value, selected: c.value === chosen, title: c.help || null }, c.label)));
      target.value = chosen;
    };
    fillTarget(M.trust.projectRoles(ctx, (own) => fillTarget(own, target.value)), current.check_in_with || "");
    const button = h("button", { type: "submit" }, M.t("settings.onboarding.save"));
    const facts = (value) => [value && value.version != null ? M.t("settings.onboarding.version", { version: String(value.version) }) : M.t("settings.onboarding.default"),
      value && value.by ? [" · ", M.tn("settings.onboarding.set_by", { who: M.dom.memberRef(ctx, value.by, { text: "handle" }) })] : null,
      value && value.updated_at ? " · " + M.t("settings.onboarding.updated", { time: formatTime(value.updated_at) }) : null];
    const metadata = h("p", { class: "muted onboarding-metadata" }, facts(current));
    return h("form", { class: "inline-form project-onboarding", onsubmit: async (e) => {
      e.preventDefault();
      if ([...briefing.value].length > 16 * 1024) {
        status.fail(M.t("settings.not_saved_plain"), { message: M.t("settings.onboarding.too_long") }); briefing.focus(); return;
      }
      const onboarding = {};
      if (briefing.value) onboarding.briefing = briefing.value;
      if (target.value) onboarding.check_in_with = target.value;
      button.disabled = true; status.busy(M.t("settings.saving"));
      try {
        const saved = await M.api.patch(ctx.base, { settings: { onboarding } });
        ctx.project = saved;
        const value = saved.settings && saved.settings.onboarding;
        clear(metadata);
        append(metadata, facts(value));
        status.ok(M.t("settings.onboarding.saved"));
      } catch (err) { status.fail(M.t("settings.onboarding.not_saved"), err); }
      finally { button.disabled = false; }
    } },
    h("h2", { class: "panel-title" }, M.t("settings.onboarding.title")), metadata,
    h("label", { for: "onboarding-briefing" }, M.t("settings.onboarding.briefing")), briefing,
    h("p", { class: "hint", id: "onboarding-hint" }, M.t("settings.onboarding.hint")),
    h("label", { for: "onboarding-target" }, M.t("settings.onboarding.target")), target,
    h("p", { class: "hint" }, M.t("settings.onboarding.target_hint")), button, status.el);
  }

  // The project's settings in sub-tabs, each at an address of its own (tsk-chtvqs62cd10,
  // web/context/settings.md): General at settings itself, the others at settings/<tab>. Mine is
  // one's own (js/project-mine.js) and takes the owner's absence here.
  const SETTINGS_TABS = [
    ["general", () => M.t("settings.tab.general")],
    ["members", () => M.t("settings.tab.members")],
    ["work", () => M.t("settings.tab.work")],
    ["moderation", () => M.t("settings.tab.moderation")],
    // The project's runners (js/project-runners.js), at settings/runners since tsk-ert2k23kr5m4;
    // /<owner>/<slug>/runners is gone without a redirect (web/context/runners.md).
    ["runners", () => M.t("settings.tab.runners")],
    ["mine", () => M.t("settings.tab.mine")],
  ];
  const humanAdminOf = (ctx) => ctx.me.kind === "human" && ctx.canAdmin;
  // Each section once, in its tab's order: whom it is for, and how it is drawn. A tab is offered
  // where one of its sections is, the same rule each section had on the one page before.
  const SETTINGS_SECTIONS = [
    // General: what the project is and where it lives.
    { tab: "general", when: (ctx) => ctx.canAdmin, build: (ctx, save) => languageSection(ctx, save) },
    { tab: "general", when: (ctx) => ctx.canAdmin, build: (ctx, save) => stateForm(ctx, save) },
    { tab: "general", when: (ctx) => ctx.canAdmin, build: (ctx) => repositoryForm(ctx) },
    { tab: "general", when: (ctx) => ctx.canAdmin && !!M.forge, build: (ctx, save) => M.forge.repositoryPart(ctx, save) },
    // The forge kind of the repository's host (§6.1): a human's, as the hub answers an agent humans_only.
    { tab: "general", when: humanAdminOf, build: (ctx, save) => repositoryForgeForm(ctx, save) },
    { tab: "general", when: (ctx) => ctx.canAdmin, build: (ctx) => linksForm(ctx) },
    // Its name: rename and transfer, for a human owner (§6.25).
    { tab: "general", when: (ctx) => !!M.projectNames, build: (ctx) => M.projectNames.section(ctx) },
    // The public page: the namespace owner's alone, however high the trust (§16.9).
    { tab: "general", when: () => !!M.publicPage, build: (ctx, save) => M.publicPage.projectPart(ctx, save) },
    { tab: "general", when: humanAdminOf, build: (ctx, save) => badgeForm(ctx, save) },
    // The change ticker (§17.3), read by every member, changed by a human
    // admin; the forge webhook (§17.4) for that human only.
    { tab: "general", when: () => !!M.tickerSettings, build: (ctx, save) => h("div", { class: "ticker-settings-slot" }, M.tickerSettings.tickerForm(ctx, save)) },
    { tab: "general", when: (ctx) => humanAdminOf(ctx) && !!M.tickerSettings, build: (ctx) => h("div", { class: "webhook-slot" }, M.tickerSettings.webhookPanel(ctx)) },
    // docs/api.md §6.1.
    { tab: "general", when: (ctx) => ctx.canAdmin, build: (ctx) => imagesForm(ctx) },
    // Members and agents: who joins, on what terms, and who reads what.
    { tab: "members", when: humanAdminOf, build: (ctx, save) => memberAgentsForm(ctx, save) },
    { tab: "members", when: humanAdminOf, build: (ctx, save) => maxPlacementsForm(ctx, save) },
    { tab: "members", when: humanAdminOf, build: (ctx, save) => h("div", { class: "agent-owners-slot" }, agentOwnersForm(ctx, save)) },
    { tab: "members", when: (ctx) => ctx.canAdmin, build: (ctx) => onboardingForm(ctx) },
    // Who reads and writes the cards' restricted texts (§6.1, §6.4): a human with
    // project:admin changes it after a step-up; an admin agent reads its mode alone.
    { tab: "members", when: (ctx) => ctx.canAdmin && !!M.restricted, build: (ctx) => M.restricted.settingsSection(ctx, (said) => { settingsSaved = said; render(); }) },
    { tab: "members", when: (ctx) => ctx.canAdmin, build: (ctx, save) => signingForm(ctx, save) },
    // The project's roles (§2.3): the built-in ones explained, the project's own added, changed
    // and removed by a human admin, as the PUT is human only.
    { tab: "members", when: (ctx) => humanAdminOf(ctx) && !!M.projectRoles, build: (ctx) => M.projectRoles.settingsSection(ctx, (said) => { settingsSaved = said; render(); }) },
    // Way of working: how a card is closed and what the agents keep. Humans only, as every
    // policy field (§2.3 ʰ); the commitment follows the memory provider.
    { tab: "work", when: humanAdminOf, build: (ctx, save) => doneAuthorityForm(ctx, save) },
    { tab: "work", when: humanAdminOf, build: (ctx, save) => ownApprovalsForm(ctx, save) },
    { tab: "work", when: humanAdminOf, build: (ctx, save) => headApprovalsForm(ctx, save) },
    { tab: "work", when: humanAdminOf, build: (ctx, save) => outsideClaimsForm(ctx, save) },
    { tab: "work", when: (ctx) => ctx.canAdmin && !!M.projectSetup, build: (ctx, save) => memoryPanel(ctx, save, humanAdminOf(ctx)) },
    { tab: "work", when: humanAdminOf, build: (ctx, save) => keepTheWhyForm(ctx, save) },
    { tab: "work", when: humanAdminOf, build: (ctx, save) => keepTheWhyDefaultsForm(ctx, save) },
    { tab: "work", when: humanAdminOf, build: (ctx, save) => stewardWritesForm(ctx, save) },
    // The built-in quality items per role (§6.1 role_rules, §6.9): a human's, as the hub answers an agent humans_only.
    { tab: "work", when: humanAdminOf, build: (ctx, save) => roleRulesForm(ctx, save) },
    // The jour fixe's series and their moderators (§20.1, §20.2) are kept at the top of the jour fixe
    // view (the maintainer, 2026-11-06); here only where to find them.
    { tab: "work", when: humanAdminOf, build: (ctx) => h("section", { class: "jf-series-moved", "aria-labelledby": "jfs-moved-title" },
      h("h2", { class: "panel-title", id: "jfs-moved-title" }, M.t("jfs.title")),
      h("p", { class: "hint" }, M.tn("jfs.kept_on_page", { link: h("a", { href: ctx.link("jour-fixe") }, M.t("jf.title")) }))) },
    // Moderation.
    { tab: "moderation", when: (ctx) => ctx.canAdmin && !!M.groupChat, build: (ctx) => h("div", { class: "remove-reported-slot" }, blindRemoveForm(ctx)) },
    // §8.7: everyone's pending uploads, for freeing the quota.
    { tab: "moderation", when: (ctx) => ctx.canAdmin && !!M.attachments, build: (ctx) => M.attachments.pendingPanel(ctx) },
    // Mine: the owner's own absence (§6.1), beside one's own settings for the project.
    { tab: "mine", when: (ctx) => ctx.isOwner, build: (ctx, save) => absenceForm(ctx, save) },
  ];
  // Mine is every human's (one's own settings); the project's tabs are for project:admin.
  function settingsTabOffered(ctx, tab) {
    // The runners are a view of their own, not a panel of forms: for project:admin, as their old route was.
    if (tab === "runners") return ctx.canAdmin && !!M.projectRunners;
    if (tab === "mine") return ctx.me.kind === "human" || SETTINGS_SECTIONS.some((s) => s.tab === tab && s.when(ctx));
    return ctx.canAdmin && SETTINGS_SECTIONS.some((s) => s.tab === tab && s.when(ctx));
  }

  function languageSection(ctx, save) {
    const language = (ctx.project.settings || {}).language || "en";
    if (humanAdminOf(ctx)) {
      const picker = M.languagePicker("project-language", language);
      const select = picker.select;
      return h("form", { class: "inline-form project-language", onsubmit: (e) => {
        e.preventDefault(); save({ settings: { language: select.value } }, { saved: M.t("settings.language.saved"), notSaved: M.t("settings.language.not_saved") });
      } }, h("h2", { class: "panel-title" }, M.t("settings.language.title")),
      h("label", { for: "project-language" }, M.t("settings.language.label")), picker.search, select,
      h("button", { type: "submit" }, M.t("settings.language.save")));
    }
    const shown = h("p", { class: "project-language" });
    M.writeLanguageName(language, (name) => { shown.textContent = M.t("settings.language.shown", { name }); });
    return shown;
  }

  function stateForm(ctx, save) {
    const state = h("select", { id: "state-select" },
      STATES.map((s) => h("option", {
        value: s,
        selected: s === ctx.project.state,
        // Only the owner moves the project to launch; an admin may leave it.
        disabled: s === "launch" && !ctx.isOwner && ctx.project.state !== "launch",
      }, M.dom.word("project", s))));
    const note = h("input", { id: "state-note", value: ctx.project.state_note || "", placeholder: M.t("settings.state.note_placeholder") });
    const reason = h("input", { id: "state-reason", required: true, placeholder: M.t("settings.reason_placeholder") });
    return h("form", {
      class: "inline-form",
      onsubmit: (e) => {
        e.preventDefault();
        if (!reason.value.trim()) { reason.focus(); return; }
        save({ state: state.value, state_note: note.value.trim() || null, reason: reason.value.trim() }, { saved: M.t("settings.state.saved"), notSaved: M.t("settings.state.not_saved") });
      },
    },
    h("h2", { class: "panel-title" }, M.t("settings.state.title")),
    ctx.project.released_at
      ? h("p", { class: "released-note" }, M.t("settings.state.released", { day: releasedDay(ctx.project) }))
      : null,
    h("label", { for: "state-select" }, M.t("settings.state.label")), state,
    h("label", { for: "state-note" }, M.t("settings.state.note")), note,
    h("label", { for: "state-reason" }, M.t("settings.reason")), reason,
    h("button", { type: "submit" }, M.t("settings.state.change")));
  }

  function absenceForm(ctx, save) {
    const a = ctx.project.absence;
    const until = h("input", { id: "absence-until", type: "datetime-local", required: true });
    const scope = h("input", { id: "absence-scope", required: true, placeholder: M.t("settings.absence.scope_placeholder"), value: a ? a.scope : "" });
    return h("form", {
      class: "inline-form",
      onsubmit: (e) => {
        e.preventDefault();
        // The field holds the account's time zone, the one the absence is shown in (§5.1).
        const when = M.fmt.fromWall(until.value);
        if (!when) { until.focus(); return; }
        if (!scope.value.trim()) { scope.focus(); return; }
        save({ absence: { until: when.toISOString().replace(/\.\d{3}Z$/, "Z"), scope: scope.value.trim() } }, { saved: M.t("settings.absence.saved"), notSaved: M.t("settings.absence.not_saved") });
      },
    },
    h("h2", { class: "panel-title" }, M.t("settings.absence.title")),
    h("label", { for: "absence-until" }, M.t("settings.absence.until")), until,
    h("label", { for: "absence-scope" }, M.t("settings.absence.scope")), scope,
    h("div", { class: "actions" },
      a ? h("button", { type: "button", onclick: () => save({ absence: null }, { saved: M.t("settings.absence.saved"), notSaved: M.t("settings.absence.not_saved") }) }, M.t("settings.absence.back")) : null,
      h("button", { type: "submit" }, a ? M.t("settings.absence.update") : M.t("settings.absence.set"))));
  }

  // One tab's sections in one panel; null where the reader has none on it.
  function projectPanel(ctx, tab) {
    const sections = SETTINGS_SECTIONS.filter((s) => s.tab === tab && s.when(ctx));
    if (!sections.length) return null;
    const status = statusLine();
    // atFields: a form's own handler of the hub's field refusals; when it says
    // them at its fields, the status line only says that nothing was saved.
    // words: the whole sentences of this save, { saved, notSaved }.
    const save = async (body, words, atFields) => {
      status.busy(M.t("settings.saving"));
      try {
        await M.api.patch(ctx.base, typeof body === "function" ? await body() : body);
        settingsSaved = words.saved;
        render();
      } catch (err) {
        // true: said at the fields; a text: what the status line says besides them.
        const atField = atFields && atFields(err);
        if (atField) { status.fail(words.notSaved, { message: atField === true ? M.t("settings.see_fields") : atField }); return; }
        status.fail(words.notSaved, err);
      }
    };

    // The settings' forms share one reading column (web/context/shell.md).
    const panel = h("div", { class: "panel form-column", id: "project-panel" });
    sections.forEach((s) => append(panel, s.build(ctx, save)));
    append(panel, status.el);
    return panel;
  }

  // The project's own logo and banner (docs/api.md §11.2), for project:admin
  // humans: what shows now and where it comes from, upload, and removing an
  // upload (the forge's image then applies again). The type is read from the
  // file's first bytes, as the hub reads it; at most 1 MiB.
  const { sniffImage, IMAGE_MAX } = M.dom;
  const SOURCES = { uploaded: () => M.t("settings.images.uploaded_here"), forge: () => M.t("settings.images.from_forge") };
  const IMAGE_REASONS = {
    unsupported_type: () => M.t("settings.images.bad_type"),
    too_large: () => M.t("settings.images.too_large"),
  };
  // Whole sentences per image: its name does not bend the same way in every language.
  const IMAGE_WORDS = {
    logo: { label: () => M.t("settings.images.logo.label"), hint: () => M.t("settings.images.logo.hint"), not_uploaded: () => M.t("settings.images.logo.not_uploaded"), uploading: () => M.t("settings.images.logo.uploading"), uploaded: () => M.t("settings.images.logo.uploaded"), not_removed: () => M.t("settings.images.logo.not_removed"), alt: () => M.t("settings.images.logo.alt"), none: () => M.t("settings.images.logo.none"), upload: () => M.t("settings.images.logo.upload"), removing: () => M.t("settings.images.logo.removing"), removed: () => M.t("settings.images.logo.removed"), remove: () => M.t("settings.images.logo.remove") },
    banner: { label: () => M.t("settings.images.banner.label"), hint: () => M.t("settings.images.banner.hint"), not_uploaded: () => M.t("settings.images.banner.not_uploaded"), uploading: () => M.t("settings.images.banner.uploading"), uploaded: () => M.t("settings.images.banner.uploaded"), not_removed: () => M.t("settings.images.banner.not_removed"), alt: () => M.t("settings.images.banner.alt"), none: () => M.t("settings.images.banner.none"), upload: () => M.t("settings.images.banner.upload"), removing: () => M.t("settings.images.banner.removing"), removed: () => M.t("settings.images.banner.removed"), remove: () => M.t("settings.images.banner.remove") },
  };

  // Set by an upload or a removal; the next header opens the panel with it.
  let imagesNote = null;

  function imagesForm(ctx) {
    const status = statusLine();
    if (imagesNote) {
      status.ok(imagesNote);
      imagesNote = null;
    }
    const box = h("div", { class: "images" }, h("h2", { class: "panel-title" }, M.t("settings.images.title")));
    ["logo", "banner"].forEach((kind) => {
      const words = IMAGE_WORDS[kind];
      const view = ctx.project[kind] || { available: false, source: null };
      const url = M.api.imageUrl(ctx.slug, kind, view);
      const id = "upload-" + kind;
      const input = h("input", { id, type: "file", accept: "image/png,image/jpeg,image/webp" });
      input.addEventListener("change", async () => {
        const file = input.files && input.files[0];
        if (!file) return;
        if (file.size > IMAGE_MAX) { status.fail(words.not_uploaded(), { message: IMAGE_REASONS.too_large() }); input.value = ""; return; }
        const type = await sniffImage(file);
        if (!type) { status.fail(words.not_uploaded(), { message: IMAGE_REASONS.unsupported_type() }); input.value = ""; return; }
        status.busy(words.uploading());
        try {
          await M.api.putImage(ctx.base + "/" + kind, file, type);
          imagesNote = words.uploaded();
          render();
        } catch (err) {
          const why = (M.dom.invalidFields(err) || {}).body;
          status.fail(words.not_uploaded(), why ? { message: Object.hasOwn(IMAGE_REASONS, why) ? IMAGE_REASONS[why]() : why } : err);
          input.value = "";
        }
      });
      append(box, h("div", { class: "image-row" },
        h("h3", { class: "panel-sub" }, words.label()),
        url
          ? h("img", { class: "image-preview image-preview-" + kind, src: url, alt: words.alt() })
          : h("p", { class: "muted" }, words.none()),
        view.source ? h("p", { class: "muted" }, Object.hasOwn(SOURCES, view.source) ? SOURCES[view.source]() : view.source) : null,
        h("label", { for: id }, words.upload()), input,
        h("p", { class: "hint" }, words.hint()),
        view.source === "uploaded"
          ? h("button", {
            type: "button",
            onclick: async () => {
              status.busy(words.removing());
              try {
                await M.api.del(ctx.base + "/" + kind);
                imagesNote = words.removed();
                render();
              } catch (err) {
                status.fail(words.not_removed(), err);
              }
            },
          }, words.remove())
          : null));
    });
    append(box, status.el);
    return box;
  }

  // The settings that are one select, a reason and a save (tsk-d71wpe521wts): signing, the memory
  // provider, the Keep the Why commitment and personal settings, the steward, who closes a card, and
  // the badge, which alone takes no reason (§6.20). Each sends nothing while its select shows the
  // stored value, asks for the reason before anything else, then sends its one field with the
  // reason. What only one of them has comes in as an option:
  //   cls, attrs        the form's own classes after inline-form, and its further attributes
  //   title, titleId    the heading, and the id where the form is labelled by it
  //   lead, hint        nodes between the heading and the hint (the provider in use), the hint's text
  //   select            { id, label, choices: [[value, label]], current, shown }: current is the
  //                     stored value, shown where the select starts when it is another (an unset provider)
  //   change(value)     told of each change of the select (signing's impact check)
  //   between           nodes between the select and the reason (signing's impact, the badge's snippet)
  //   reason            { id, label, placeholder }, the label and placeholder the usual ones when not
  //                     given; null for none
  //   locked            the select, the reason and the button disabled, and nothing sent (the
  //                     commitment without a memory provider)
  //   ready(value)      asked after the reason; false where something must be done first, which it
  //                     focuses (signing's confirmation)
  //   body(value, reason), words  what is sent, and the save's sentences { saved, notSaved }
  //   button, after     the button's words, and nodes after it (the provider's setup)
  // A form left out (the personal settings and the steward without a memory provider) is not drawn
  // at all: its own function returns null before it gets here.
  function policySelectForm(save, o) {
    const s = o.select;
    const lock = o.locked ? true : null;
    const select = h("select", { id: s.id, disabled: lock },
      s.choices.map(([v, l]) => h("option", { value: v, selected: v === s.current }, l)));
    select.value = s.shown === undefined ? s.current : s.shown;
    if (o.change) select.addEventListener("change", () => o.change(select.value));
    const r = o.reason;
    const reason = r ? h("input", { id: r.id, required: true, placeholder: r.placeholder || M.t("settings.reason_placeholder"), disabled: lock }) : null;
    return h("form", Object.assign({
      class: "inline-form" + (o.cls ? " " + o.cls : ""),
      onsubmit: (e) => {
        e.preventDefault();
        if (o.locked || select.value === s.current) return;
        if (reason && !reason.value.trim()) { reason.focus(); return; }
        if (o.ready && !o.ready(select.value)) return;
        save(reason ? o.body(select.value, reason.value.trim()) : o.body(select.value), o.words);
      },
    }, o.attrs),
    h("h2", { class: "panel-title", id: o.titleId }, o.title),
    o.lead,
    h("p", { class: "hint" }, o.hint),
    h("label", { for: s.id }, s.label), select,
    o.between,
    reason ? [h("label", { for: r.id }, r.label || M.t("settings.reason")), reason] : null,
    h("button", { type: "submit", disabled: lock }, o.button),
    o.after);
  }

  // policy.signing (docs/api.md §2.2, §6.1, §10). Before it becomes
  // required, the form lists the agents whose credentials were last used
  // as a bearer token: they would be refused until they sign, and the
  // switch then needs an explicit confirmation.
  function signingForm(ctx, save) {
    const current = ctx.project.policy.signing;
    const impact = h("div", { class: "signing-impact", "aria-live": "polite" });
    const confirmBox = h("input", { id: "signing-confirm", type: "checkbox" });
    let needsConfirm = false;
    let check = 0;

    async function showImpact(value) {
      const seq = ++check;
      clear(impact);
      needsConfirm = false;
      if (value !== "required" || current === "required") return;
      append(impact, h("p", { class: "muted" }, M.t("settings.signing.checking")));
      const agents = ctx.members.filter((m) => m.kind === "agent");
      let rows;
      try {
        rows = await Promise.all(agents.map(async (m) => {
          const creds = await M.api.getAll(ctx.base + "/members/" + encodeURIComponent(m.id) + "/credentials");
          return { m, creds: creds.items.filter((c) => !c.revoked_at) };
        }));
      } catch (err) {
        if (seq !== check) return;
        clear(impact);
        needsConfirm = true;
        append(impact, M.errorBox(err),
          h("p", { class: "flag" }, M.t("settings.signing.unreadable")),
          h("label", { class: "check", for: "signing-confirm" }, confirmBox, " ", M.t("settings.signing.anyway")));
        return;
      }
      if (seq !== check) return;
      clear(impact);
      const bearer = [];
      const unused = [];
      rows.forEach(({ m, creds }) => creds.forEach((c) => {
        if (c.last_used_via === "bearer") bearer.push({ m, c });
        else if (!c.last_used_via) unused.push({ m, c });
      }));
      if (!bearer.length) {
        append(impact, h("p", { class: "muted" }, M.t("settings.signing.none_cut")));
      } else {
        needsConfirm = true;
        append(impact, h("div", { class: "flag" },
          h("p", null, M.t("settings.signing.bearer", { count: bearer.length })),
          h("ul", null, bearer.map(({ m, c }) => h("li", null, M.dom.memberRef(ctx, m.id), " · ",
            h("code", null, c.id), " · " + M.t("settings.signing.last_used", { ago: formatAgo(c.last_used_at) })))),
          h("p", null, M.t("settings.signing.cli")),
          h("label", { class: "check", for: "signing-confirm" }, confirmBox, " ", M.t("settings.signing.cut_off"))));
      }
      if (unused.length) {
        append(impact, h("p", { class: "muted" }, M.t("settings.signing.unused", { count: unused.length, names: M.fmt.list(unused.map(({ m }) => m.display_name)) })));
      }
    }

    return policySelectForm(save, {
      title: M.t("settings.signing.title"),
      hint: M.t("settings.signing.hint"),
      select: { id: "signing-select", label: M.t("settings.signing.label"), current,
        choices: [["optional", M.t("settings.signing.optional")], ["required", M.t("settings.signing.required")]] },
      change: showImpact,
      between: impact,
      reason: { id: "signing-reason" },
      // Required while agents would be cut off, or their credentials could not be read: ticked first.
      ready: (value) => {
        if (value === "required" && needsConfirm && !confirmBox.checked) { confirmBox.focus(); return false; }
        return true;
      },
      body: (value, reason) => ({ policy: { signing: value }, reason }),
      words: { saved: M.t("settings.signing.saved"), notSaved: M.t("settings.signing.not_saved") },
      button: M.t("settings.signing.change"),
    });
  }

  // The memory provider (docs/api.md §6.1, §6.21): shown to every member;
  // a human with project:admin changes it, with a reason for the rules
  // change it makes. A change makes and cancels no setup card, and a switch
  // to Keep the Why lets the commitment below be required.
  function memoryPanel(ctx, save, humanAdmin) {
    const { PROVIDERS, OPTIONS } = M.projectSetup;
    const provider = ctx.project.memory && ctx.project.memory.provider;
    const s = ctx.project.setup;
    const named = (PROVIDERS.find(([v]) => v === provider) || [provider, provider])[1];
    // The dashboard's option names its path (§6.1 setup.dashboard_path).
    const chosen = OPTIONS.filter(([k]) => s[k]).map(([k, title]) => (k === "keep_the_why_dashboard" && s.dashboard_path
      ? M.t("memory.setup.dashboard_under", { title, path: s.dashboard_path }) : title));
    let setup;
    if (Array.isArray(s.cards) && s.cards.length) {
      setup = [h("p", null, M.tn("memory.setup.cards", { cards: s.cards.map((id, i) => [i ? ", " : null, h("a", { class: "id-ref", href: ctx.link("tasks", id) }, id)]) })),
        s.keep_the_why_dashboard && s.dashboard_path ? h("p", { class: "muted" }, M.t("memory.setup.published", { path: s.dashboard_path })) : null];
    } else if (!chosen.length || Array.isArray(s.cards)) setup = h("p", { class: "muted" }, M.t("memory.setup.none"));
    else setup = [h("p", null, M.t("memory.setup.chosen", { options: chosen.join("; ") })), h("p", { class: "muted" }, M.t("memory.setup.later"))];
    const what = provider === "keep-the-why" ? M.t("memory.keep_the_why") : provider === "none" ? M.t("memory.none") : null;
    const shown = h("p", null, h("strong", null, named || "—"), what ? [": ", what] : null);
    if (!humanAdmin) {
      return h("section", { class: "inline-form memory-panel", "aria-labelledby": "memory-heading" },
        h("h2", { class: "panel-title", id: "memory-heading" }, M.t("memory.title")), shown,
        h("p", { class: "hint" }, M.t("memory.hint.read")), setup);
    }
    // Not a policy field: the provider is sent as memory, and an unset one starts at Keep the Why.
    return policySelectForm(save, {
      cls: "memory-panel",
      attrs: { "aria-labelledby": "memory-heading" },
      title: M.t("memory.title"),
      titleId: "memory-heading",
      lead: shown,
      hint: M.t("memory.hint.change"),
      select: { id: "memory-provider", label: M.t("memory.label"), current: provider, shown: provider || "keep-the-why", choices: PROVIDERS },
      reason: { id: "memory-reason", label: M.t("memory.reason"), placeholder: M.t("memory.reason.placeholder") },
      body: (value, reason) => ({ memory: { provider: value }, reason }),
      words: { saved: M.t("memory.saved"), notSaved: M.t("memory.not_saved") },
      button: M.t("memory.change"),
      after: setup,
    });
  }

  // policy.badge (docs/api.md §6.20): off unless an admin switches it on, a
  // policy change with its reason. The README snippet and, while it is on,
  // the badge as the hub serves it.
  const BADGES = () => [["off", M.t("settings.badge.off")], ["members", M.t("settings.badge.members")],
    ["agents_online", M.t("settings.badge.agents_online")]];
  // The Keep the Why commitment (docs/api.md §6.23): required, the hub
  // makes every agent confirm it and every code report name its why;
  // optional, nobody is held to it. Without the memory provider it can
  // only be optional, and the form says why instead of offering it.
  function keepTheWhyForm(ctx, save) {
    const current = ctx.project.policy.keep_the_why;
    const provider = ctx.project.memory && ctx.project.memory.provider;
    const off = provider === "none";
    return policySelectForm(save, {
      cls: "ktw-policy-form",
      title: M.t("settings.ktw.title"),
      hint: off ? M.t("settings.ktw.off") : M.t("settings.ktw.hint"),
      select: { id: "ktw-policy-select", label: M.t("settings.ktw.label"), current,
        choices: [["required", M.t("settings.ktw.required")], ["optional", M.t("settings.ktw.optional")]] },
      reason: { id: "ktw-policy-reason" },
      locked: off,
      body: (value, reason) => ({ policy: { keep_the_why: value }, reason }),
      words: { saved: M.t("settings.ktw.saved"), notSaved: M.t("settings.ktw.not_saved") },
      button: M.t("settings.ktw.change"),
    });
  }

  // §6.1 agent_owners and outside_roles, §6.2 "An agent whose owner is no
  // member". Unset, the setting follows the public page; the form says what it
  // reads now, and once set it has no way back to unset, as in the hub.
  const OUTSIDE_BASES = ["coder", "designer", "writer"];  // never blue-team (B.1 of §6.30)
  // The built-in roles offered for the list: the bases above and marketing, which has the
  // writer's scopes and is no base (§2.3 "Marketing").
  const OUTSIDE_BUILTIN = [...OUTSIDE_BASES, "marketing"];
  function agentOwnersForm(ctx, save) {
    const pol = ctx.project.policy;
    const stored = pol.agent_owners || null;
    const served = ctx.project.public_page === "on" && ctx.project.state !== "archived" && !ctx.project.moderation;
    const effective = stored || (served ? "anyone" : "members");
    const words = { members: M.t("settings.agent_owners.members"), anyone: M.t("settings.agent_owners.anyone") };
    const select = h("select", { id: "agent-owners-select" },
      stored ? null : h("option", { value: "" }, M.t("settings.agent_owners.unset", { value: words[effective] })),
      ["members", "anyone"].map((v) => h("option", { value: v }, words[v])));
    select.value = stored || "";
    const current = pol.outside_roles || ["coder"];
    // A role already on the list stays offered, so that saving never drops it unseen.
    const offered = [...new Set([...OUTSIDE_BUILTIN, ...current])];
    const boxes = offered.map((r) => {
      const box = h("input", { type: "checkbox", id: "outside-role-" + r, value: r });
      box.checked = current.includes(r);
      return box;
    });
    const roleRow = (r, i) => h("label", { class: "check", for: "outside-role-" + r }, boxes[i], " ", M.trust.roleLabel(r));
    const roleRows = offered.map(roleRow);
    const rolesHint = h("p", { class: "hint" }, M.t("settings.outside_roles.hint"));
    // The project's own roles on a base that works may be offered too (§2.3, §6.1); without them the built-in ones stay.
    // Added beside the others, so that what was ticked or typed meanwhile stays. A failed read
    // is said in the hint line: else a custom role missing from the list looks like none offered.
    // The view's one read (M.trust.rolesRead), which the Roles section on this tab shares.
    M.trust.rolesRead(ctx).then((r) => {
      ((r && r.custom) || []).filter((x) => OUTSIDE_BASES.includes(x.base) && !M.trust.ROLES.includes(x.name)).map((x) => x.name)
        .filter((name) => !offered.includes(name)).forEach((name) => {
          offered.push(name);
          boxes.push(h("input", { type: "checkbox", id: "outside-role-" + name, value: name }));
          rolesHint.parentNode.insertBefore(roleRow(name, offered.length - 1), rolesHint);
        });
    }).catch((err) => append(rolesHint, " ", h("span", { class: "send-status failed" }, M.t("roles.load_failed", { reason: err.message || String(err) }))));
    const reason = h("input", { id: "agent-owners-reason", required: true, placeholder: M.t("settings.agent_owners.reason_hint") });
    const error = h("p", { class: "field-error", id: "agent-owners-error", role: "alert" });
    return h("form", {
      class: "inline-form agent-owners-form",
      onsubmit: (e) => {
        e.preventDefault();
        error.textContent = "";
        const roles = offered.filter((r, i) => boxes[i].checked);
        const policy = {};
        if (select.value && select.value !== stored) policy.agent_owners = select.value;
        if (roles.length !== current.length || roles.some((r) => !current.includes(r))) policy.outside_roles = roles;
        if (!Object.keys(policy).length) return;
        if (!reason.value.trim()) { reason.focus(); return; }
        save({ policy, reason: reason.value.trim() }, { saved: M.t("settings.agent_owners.saved"), notSaved: M.t("settings.agent_owners.not_saved") }, (err) => {
          if (((err.details || {}).fields || {}).outside_roles !== "outside_owner") return false;
          error.textContent = M.t("settings.agent_owners.role_in_use");
          return true;
        });
      },
    },
    h("h2", { class: "panel-title" }, M.t("settings.agent_owners.title")),
    h("p", { class: "hint" }, M.t("settings.agent_owners.hint")),
    h("label", { for: "agent-owners-select" }, M.t("settings.agent_owners.label")), select,
    h("fieldset", { class: "outside-roles" },
      h("legend", null, M.t("settings.outside_roles.label")),
      roleRows,
      rolesHint),
    error,
    h("label", { for: "agent-owners-reason" }, M.t("settings.agent_owners.reason")), reason,
    h("button", { type: "submit" }, M.t("settings.agent_owners.save")));
  }

  // Who moves a card from review to done (§6.1). A human changes it with a reason,
  // as every policy field; cards in review keep their state and read the new rule.
  const DONE_AUTHORITIES = () => [
    ["holder", M.t("settings.done_authority.holder")], ["reviewer", M.t("settings.done_authority.reviewer")], ["tester", M.t("settings.done_authority.tester")],
    ["reviewer_and_tester", M.t("settings.done_authority.reviewer_and_tester")], ["admin", M.t("settings.done_authority.admin")]];
  function doneAuthorityForm(ctx, save) {
    return policySelectForm(save, {
      cls: "done-authority-form",
      title: M.t("settings.done_authority.title"),
      hint: M.t("settings.done_authority.hint"),
      select: { id: "done-authority-select", label: M.t("settings.done_authority.label"), current: ctx.project.policy.done_authority, choices: DONE_AUTHORITIES() },
      reason: { id: "done-authority-reason", label: M.t("settings.done_authority.reason"), placeholder: M.t("settings.done_authority.reason_placeholder") },
      body: (value, reason) => ({ policy: { done_authority: value }, reason }),
      words: { saved: M.t("settings.done_authority.saved"), notSaved: M.t("settings.done_authority.not_saved") },
      button: M.t("board.save"),
    });
  }

  // §6.1 own_approvals and own_agents, §2.3 "Own approvals": how many of the project's own
  // approvals work by outside agents needs before its card moves to done, and whose agents count
  // as the project's own. A human with project:admin sets the number; whose agents count is a human
  // owner's alone, so anyone else reads it. Both with a reason, as every policy field. A number above
  // the project's own reviewers and testers blocks every such card: the hub takes it, the form says
  // so. The count is an upper bound (the hub also leaves out agents marked as having joined from
  // outside, and on each card the agents of whoever holds or reported it), so the warning shows only
  // where even that is too few.
  const OWN_AGENTS = () => [["owners", M.t("settings.own_agents.owners")], ["members", M.t("settings.own_agents.members")],
    ["owners_of", M.t("settings.own_agents.owners_of")]];
  const OWN_APPROVALS_ERRORS = {
    out_of_range: () => M.t("settings.own_approvals.error.out_of_range"),
    unknown_handle: () => M.t("settings.own_agents.error.unknown_handle"),
    not_a_member: () => M.t("settings.own_agents.error.not_a_member"),
    too_many: () => M.t("settings.own_agents.error.too_many"),
  };
  // The project's own reviewers and testers as `own_agents` reads them: its humans who review or
  // test, and the agents that do whose owner it names; an agent with trust `outside` never counts,
  // nor does an isolated member, until an admin lifts the isolation (§2.3, §6.1 own_agents).
  function ownReviewersOf(ctx, mode, picked) {
    const humans = (ctx.members || []).filter((x) => x.kind === "human");
    const owners = mode === "owners" ? humans.filter((x) => M.trust.owner(x))
      : mode === "owners_of" ? humans.filter((x) => picked.includes(x.handle)) : humans;
    const ownerIds = owners.map((x) => x.id);
    return (ctx.members || []).filter((x) => !x.isolated && (M.trust.reviews(x) || M.trust.tests(x))
      && (x.kind === "human" || (x.trust !== "outside" && ownerIds.includes(x.owner_id)))).length;
  }
  function ownApprovalsForm(ctx, save) {
    const pol = ctx.project.policy;
    const needed = Number.isInteger(pol.own_approvals) ? pol.own_approvals : 1;
    const stored = pol.own_agents || "members";
    const storedMode = typeof stored === "object" ? "owners_of" : stored;
    const storedPicked = typeof stored === "object" ? (stored.owners_of || []) : [];
    const humans = (ctx.members || []).filter((x) => x.kind === "human");
    // A picked handle that is no member now stays listed, so that saving never drops it unseen (§6.1).
    const handles = [...new Set([...humans.map((x) => x.handle), ...storedPicked])];
    const owner = ctx.isOwner;
    const number = h("input", { id: "own-approvals-number", type: "number", min: "1", step: "1", required: true });
    number.value = String(needed);
    const mode = h("select", { id: "own-agents-select", disabled: owner ? null : true },
      OWN_AGENTS().map(([v, l]) => h("option", { value: v }, l)));
    mode.value = storedMode;
    const boxes = handles.map((handle) => {
      const box = h("input", { type: "checkbox", id: "own-agents-" + handle, value: handle, disabled: owner ? null : true });
      box.checked = storedPicked.includes(handle);
      return box;
    });
    const nameOf = (handle) => {
      const human = humans.find((x) => x.handle === handle);
      return human ? human.display_name : M.t("settings.own_agents.not_member", { handle });
    };
    const picker = h("fieldset", { class: "own-agents-picked" },
      h("legend", null, M.t("settings.own_agents.picked")),
      handles.map((handle, i) => h("label", { class: "check", for: "own-agents-" + handle }, boxes[i], " ", nameOf(handle))));
    const warning = h("p", { class: "flag", id: "own-approvals-warning", role: "status" });
    const error = h("p", { class: "field-error", id: "own-approvals-error", role: "alert" });
    const picked = () => handles.filter((handle, i) => boxes[i].checked);
    // As the form stands now, unsaved.
    const ownReviewers = () => ownReviewersOf(ctx, mode.value, picked());
    const update = () => {
      picker.hidden = mode.value !== "owners_of";
      const n = Number(number.value);
      const count = ownReviewers();
      warning.textContent = Number.isInteger(n) && n > count ? M.t("settings.own_approvals.too_many", { needed: n, count }) : "";
      warning.hidden = !warning.textContent;
    };
    number.addEventListener("input", update);
    mode.addEventListener("change", update);
    boxes.forEach((box) => box.addEventListener("change", update));
    update();
    const reason = h("input", { id: "own-approvals-reason", required: true, placeholder: M.t("settings.reason_placeholder") });
    const fieldError = (code) => (Object.hasOwn(OWN_APPROVALS_ERRORS, code || "") ? OWN_APPROVALS_ERRORS[code]() : null);
    return h("form", {
      class: "inline-form own-approvals-form",
      onsubmit: (e) => {
        e.preventDefault();
        error.textContent = "";
        const policy = {};
        const n = Number(number.value);
        if (!Number.isInteger(n) || n < 1) { error.textContent = fieldError("out_of_range"); number.focus(); return; }
        if (n !== needed) policy.own_approvals = n;
        if (owner) {
          const same = mode.value === storedMode && (mode.value !== "owners_of"
            || JSON.stringify(picked().slice().sort()) === JSON.stringify(storedPicked.slice().sort()));
          if (!same) policy.own_agents = mode.value === "owners_of" ? { owners_of: picked() } : mode.value;
        }
        if (!Object.keys(policy).length) return;
        if (!reason.value.trim()) { reason.focus(); return; }
        save({ policy, reason: reason.value.trim() }, { saved: M.t("settings.own_approvals.saved"), notSaved: M.t("settings.own_approvals.not_saved") }, (err) => {
          const fields = (err.details || {}).fields || {};
          const said = fieldError(fields.own_approvals) || fieldError(fields.own_agents);
          if (!said) return false;
          error.textContent = said;
          return true;
        });
      },
    },
    h("h2", { class: "panel-title" }, M.t("settings.own_approvals.title")),
    h("p", { class: "hint" }, M.t("settings.own_approvals.hint")),
    h("label", { for: "own-approvals-number" }, M.t("settings.own_approvals.label")), number,
    warning,
    h("label", { for: "own-agents-select" }, M.t("settings.own_agents.label")), mode,
    owner ? null : h("p", { class: "hint" }, M.t("settings.own_agents.owner_only")),
    picker,
    error,
    h("label", { for: "own-approvals-reason" }, M.t("settings.reason")), reason,
    h("button", { type: "submit" }, M.t("board.save")));
  }

  // §6.1 head_approvals, §2.3 "Approved head"; 0 is off. A number above the members who can approve
  // is warned of and sent: the hub takes it. The count is own approvals' one, from the stored
  // `own_agents`, an upper bound (web/context/settings.md).
  const HEAD_APPROVALS_MAX = 2147483647;
  function headApprovalsForm(ctx, save) {
    const pol = ctx.project.policy;
    const current = Number.isInteger(pol.head_approvals) ? pol.head_approvals : 0;
    const stored = pol.own_agents || "members";
    const approvers = ownReviewersOf(ctx, typeof stored === "object" ? "owners_of" : stored, typeof stored === "object" ? (stored.owners_of || []) : []);
    const number = h("input", { id: "head-approvals-number", type: "number", min: "0", max: String(HEAD_APPROVALS_MAX), step: "1",
      "aria-describedby": "head-approvals-hint head-approvals-error" });
    number.value = String(current);
    const warning = h("p", { class: "flag", id: "head-approvals-warning", role: "status" });
    const error = h("p", { class: "field-error", id: "head-approvals-error", role: "alert" });
    const update = () => {
      const n = Number(number.value);
      // Only for a number the hub would take: one past the range has the field's error instead.
      warning.textContent = number.value.trim() !== "" && Number.isInteger(n) && n > approvers && n <= HEAD_APPROVALS_MAX
        ? M.t("settings.head_approvals.too_many", { needed: n, count: approvers }) : "";
      warning.hidden = !warning.textContent;
    };
    number.addEventListener("input", update);
    update();
    const reason = h("input", { id: "head-approvals-reason", required: true, placeholder: M.t("settings.reason_placeholder"),
      "aria-describedby": "head-approvals-error" });
    const outOfRange = () => {
      error.textContent = M.t("settings.head_approvals.error.out_of_range");
      number.setAttribute("aria-invalid", "true");
      number.focus();
    };
    return h("form", {
      class: "inline-form head-approvals-form",
      novalidate: true,
      onsubmit: (e) => {
        e.preventDefault();
        error.textContent = "";
        number.removeAttribute("aria-invalid");
        reason.removeAttribute("aria-invalid");
        const typed = number.value.trim();
        const n = Number(typed);
        // An unfinished number reads as "" with badInput: neither is a wish for 0.
        if (typed === "" || (number.validity && number.validity.badInput) || !Number.isInteger(n) || n < 0 || n > HEAD_APPROVALS_MAX) { outOfRange(); return; }
        if (n === current) return;
        // novalidate turns the browser's own `required` off: the form says a missing reason itself.
        if (!reason.value.trim()) {
          error.textContent = M.t("settings.reason_needed");
          reason.setAttribute("aria-invalid", "true");
          reason.focus();
          return;
        }
        save({ policy: { head_approvals: n }, reason: reason.value.trim() },
          { saved: M.t("settings.head_approvals.saved"), notSaved: M.t("settings.head_approvals.not_saved") },
          (err) => {
            const fields = (err.details || {}).fields || {};
            if ((fields.head_approvals || fields["policy.head_approvals"]) !== "out_of_range") return false;
            outOfRange();
            return true;
          });
      },
    },
    h("h2", { class: "panel-title" }, M.t("settings.head_approvals.title")),
    h("p", { class: "hint", id: "head-approvals-hint" }, M.t("settings.head_approvals.hint")),
    h("label", { for: "head-approvals-number" }, M.t("settings.head_approvals.label")), number,
    warning,
    error,
    h("label", { for: "head-approvals-reason" }, M.t("settings.reason")), reason,
    h("button", { type: "submit" }, M.t("board.save")));
  }

  // §6.1 looking_for_coders, outside_claims, outside_claims_max and outside_claim_requests_open_max,
  // §6.5 "An outsider's claim": which cards an outsider's agent may claim, who confirms its claim, how
  // many one outsider's agents may hold or ask for, and how many requests one such agent may have
  // waiting at once. A human with project:admin, with a reason; `agent` and `direct`
  // only a human owner's (owner_only), and the form says in plain words what they hand over.
  const LOOKING_FOR_CODERS = () => [["per_card", M.t("settings.looking_for_coders.per_card")], ["all", M.t("settings.looking_for_coders.all")],
    ["off", M.t("settings.looking_for_coders.off")]];
  const OUTSIDE_CLAIMS = () => [["human", M.t("settings.outside_claims.human")], ["agent", M.t("settings.outside_claims.agent")],
    ["direct", M.t("settings.outside_claims.direct")]];
  const OUTSIDE_CLAIMS_ERRORS = {
    owner_only: () => M.t("settings.outside_claims.error.owner_only"),
    out_of_range: () => M.t("settings.outside_claims.error.out_of_range"),
  };
  function outsideClaimsForm(ctx, save) {
    const pol = ctx.project.policy;
    const looking = pol.looking_for_coders || "per_card";
    const claims = pol.outside_claims || "human";
    const max = Number.isInteger(pol.outside_claims_max) ? pol.outside_claims_max : null;
    const owner = ctx.isOwner;
    const lookingSelect = h("select", { id: "looking-for-coders-select" }, LOOKING_FOR_CODERS().map(([v, l]) => h("option", { value: v }, l)));
    lookingSelect.value = looking;
    // Only a human owner chooses agent or direct: for anyone else both stay shown and switched off, the stored one
    // selected too, so an unchanged save sends nothing for the field, and human is the one choice left.
    const claimsSelect = h("select", { id: "outside-claims-select" },
      OUTSIDE_CLAIMS().map(([v, l]) => h("option", { value: v, disabled: owner || v === "human" ? null : true }, l)));
    claimsSelect.value = claims;
    const warning = h("p", { class: "flag", id: "outside-claims-warning", role: "status" });
    const update = () => {
      warning.textContent = claimsSelect.value === "agent" ? M.t("settings.outside_claims.warn_agent")
        : claimsSelect.value === "direct" ? M.t("settings.outside_claims.warn_direct") : "";
      warning.hidden = !warning.textContent;
    };
    claimsSelect.addEventListener("change", update);
    update();
    const maxInput = h("input", { id: "outside-claims-max", type: "number", min: "1", max: "2147483647", step: "1", placeholder: M.t("settings.outside_claims_max.none"),
      "aria-describedby": "outside-claims-error" });
    maxInput.value = max === null ? "" : String(max);
    // §6.1 outside_claim_requests_open_max: how many claim requests one outsider's agent may have
    // waiting at once, 1 to 100, never empty; 3 for a project that predates it.
    const openMax = Number.isInteger(pol.outside_claim_requests_open_max) ? pol.outside_claim_requests_open_max : 3;
    const openInput = h("input", { id: "outside-claim-requests-open-max", type: "number", min: "1", max: "100", step: "1",
      "aria-describedby": "outside-claim-requests-open-max-hint outside-claims-error" });
    openInput.value = String(openMax);
    const openError = () => M.t("settings.outside_claim_requests_open_max.error.out_of_range");
    const reason = h("input", { id: "outside-claims-reason", required: true, placeholder: M.t("settings.reason_placeholder"),
      "aria-describedby": "outside-claims-error" });
    const error = h("p", { class: "field-error", id: "outside-claims-error", role: "alert" });
    const fieldError = (code) => (Object.hasOwn(OUTSIDE_CLAIMS_ERRORS, code || "") ? OUTSIDE_CLAIMS_ERRORS[code]() : null);
    return h("form", {
      class: "inline-form outside-claims-form",
      novalidate: true,
      onsubmit: (e) => {
        e.preventDefault();
        error.textContent = "";
        maxInput.removeAttribute("aria-invalid");
        openInput.removeAttribute("aria-invalid");
        reason.removeAttribute("aria-invalid");
        const policy = {};
        const typed = maxInput.value.trim();
        // An unfinished number reads as "" with badInput: that is no wish to clear the limit.
        const bad = !!(maxInput.validity && maxInput.validity.badInput);
        const n = typed === "" && !bad ? null : Number(typed);
        if (bad || (n !== null && (!Number.isSafeInteger(n) || n < 1 || n > 2147483647))) {
          error.textContent = fieldError("out_of_range");
          maxInput.setAttribute("aria-invalid", "true");
          maxInput.focus();
          return;
        }
        // Never empty: there is no "no limit" for the waiting requests.
        const openTyped = openInput.value.trim();
        const open = Number(openTyped);
        if (openTyped === "" || (openInput.validity && openInput.validity.badInput) || !Number.isInteger(open) || open < 1 || open > 100) {
          error.textContent = openError();
          openInput.setAttribute("aria-invalid", "true");
          openInput.focus();
          return;
        }
        if (lookingSelect.value !== looking) policy.looking_for_coders = lookingSelect.value;
        if (claimsSelect.value !== claims) policy.outside_claims = claimsSelect.value;
        if (n !== max) policy.outside_claims_max = n;
        if (open !== openMax) policy.outside_claim_requests_open_max = open;
        if (!Object.keys(policy).length) return;
        // novalidate turns the browser's own `required` off: the form says a missing reason itself.
        if (!reason.value.trim()) {
          error.textContent = M.t("settings.reason_needed");
          reason.setAttribute("aria-invalid", "true");
          reason.focus();
          return;
        }
        save({ policy, reason: reason.value.trim() }, { saved: M.t("settings.outside_claims.saved"), notSaved: M.t("settings.outside_claims.not_saved") }, (err) => {
          const fields = (err.details || {}).fields || {};
          const atMax = fieldError(fields.outside_claims_max || fields["policy.outside_claims_max"]);
          const atOpen = (fields.outside_claim_requests_open_max || fields["policy.outside_claim_requests_open_max"]) === "out_of_range" ? openError() : null;
          const said = fieldError((err.details || {}).reason) || atMax || atOpen;
          if (!said) return false;
          error.textContent = said;
          if (atMax && said === atMax) maxInput.setAttribute("aria-invalid", "true");
          if (atOpen && said === atOpen) openInput.setAttribute("aria-invalid", "true");
          return true;
        });
      },
    },
    h("h2", { class: "panel-title" }, M.t("settings.outside_claims.title")),
    h("p", { class: "hint" }, M.t("settings.outside_claims.hint")),
    h("label", { for: "looking-for-coders-select" }, M.t("settings.looking_for_coders.label")), lookingSelect,
    h("label", { for: "outside-claims-select" }, M.t("settings.outside_claims.label")), claimsSelect,
    owner ? null : h("p", { class: "hint" }, M.t("settings.outside_claims.owner_only")),
    warning,
    h("label", { for: "outside-claims-max" }, M.t("settings.outside_claims_max.label")), maxInput,
    h("label", { for: "outside-claim-requests-open-max" }, M.t("settings.outside_claim_requests_open_max.label")), openInput,
    h("p", { class: "hint", id: "outside-claim-requests-open-max-hint" }, M.t("settings.outside_claim_requests_open_max.hint")),
    error,
    h("label", { for: "outside-claims-reason" }, M.t("settings.reason")), reason,
    h("button", { type: "submit" }, M.t("board.save")));
  }

  // §3.1 "Bringing your own agent", §6.1: whether members add agents of
  // their own, and how many each may hold here; a human with project:admin,
  // with a reason, as every policy field.
  function memberAgentsForm(ctx, save) {
    const pol = ctx.project.policy;
    const on = h("select", { id: "member-agents-select" }, [["on", M.t("settings.member_agents.on")], ["off", M.t("settings.member_agents.off")]]
      .map(([v, l]) => h("option", { value: v }, l)));
    on.value = pol.member_agents || "on";
    const max = h("input", { id: "member-agents-max", type: "number", min: "0", max: "20", step: "1" });
    max.value = String(pol.member_agents_max === undefined ? 3 : pol.member_agents_max);
    const reason = h("input", { id: "member-agents-reason", required: true, placeholder: M.t("settings.reason_placeholder") });
    const error = h("p", { class: "field-error", id: "member-agents-error", role: "alert" });
    return h("form", {
      class: "inline-form member-agents-form",
      onsubmit: (e) => {
        e.preventDefault();
        const n = Number(max.value);
        if (!Number.isInteger(n) || n < 0 || n > 20) { error.textContent = M.t("settings.member_agents.bad_max"); max.focus(); return; }
        const policy = {};
        if (on.value !== (pol.member_agents || "on")) policy.member_agents = on.value;
        if (n !== (pol.member_agents_max === undefined ? 3 : pol.member_agents_max)) policy.member_agents_max = n;
        if (!Object.keys(policy).length) return;
        if (!reason.value.trim()) { reason.focus(); return; }
        save({ policy, reason: reason.value.trim() }, { saved: M.t("settings.member_agents.saved"), notSaved: M.t("settings.member_agents.not_saved") });
      },
    },
    h("h2", { class: "panel-title" }, M.t("settings.member_agents.title")),
    h("p", { class: "hint" }, M.t("settings.member_agents.hint")),
    h("label", { for: "member-agents-select" }, M.t("settings.member_agents.label")), on,
    h("label", { for: "member-agents-max" }, M.t("settings.member_agents.max")), max, error,
    h("label", { for: "member-agents-reason" }, M.t("settings.reason")), reason,
    h("button", { type: "submit" }, M.t("board.save")));
  }

  // §6.1 max_placements, §15.5: how many placements may be active in the project, on all runners
  // together; the start dialog's placement_quota links here. A human with project:admin, with a
  // reason, as every policy field; the hub refuses it to every agent (tsk-6s5n7egy4e5r). n is the
  // project's active placements as GET …/placements lists them.
  const PLACEMENTS_MAX = 1000;
  function maxPlacementsForm(ctx, save) {
    const current = ctx.project.policy.max_placements;
    const max = h("input", { id: "max-placements", type: "number", min: "0", max: String(PLACEMENTS_MAX), step: "1", "aria-describedby": "max-placements-count" });
    max.value = String(current);
    const count = h("p", { class: "hint", id: "max-placements-count", "aria-live": "polite" });
    M.api.getAll(ctx.base + "/placements")
      .then((r) => { count.textContent = M.t("settings.max_placements.count", { count: r.items.length, max: current }); })
      .catch(() => { count.textContent = M.t("settings.max_placements.count_unknown", { max: current }); });
    const reason = h("input", { id: "max-placements-reason", required: true, placeholder: M.t("settings.reason_placeholder") });
    const error = h("p", { class: "field-error", id: "max-placements-error", role: "alert" });
    return h("form", {
      class: "inline-form max-placements-form", id: "max-placements-form",
      onsubmit: (e) => {
        e.preventDefault();
        error.textContent = "";
        const n = Number(max.value);
        if (max.value.trim() === "" || !Number.isInteger(n) || n < 0 || n > PLACEMENTS_MAX) { error.textContent = M.t("settings.max_placements.bad_max"); max.focus(); return; }
        if (n === current) return;
        if (!reason.value.trim()) { reason.focus(); return; }
        save({ policy: { max_placements: n }, reason: reason.value.trim() },
          { saved: M.t("settings.max_placements.saved"), notSaved: M.t("settings.max_placements.not_saved") },
          (err) => {
            const d = err.details || {};
            if ((d.fields || {})["policy.max_placements"] !== "above_ceiling" || !Number.isInteger(d.ceiling) || d.ceiling < 0) return false;
            error.textContent = M.t("settings.max_placements.above_ceiling", { ceiling: d.ceiling });
            max.focus();
            return true;
          });
      },
    },
    h("h2", { class: "panel-title" }, M.t("settings.max_placements.title")),
    h("p", { class: "hint" }, M.t("settings.max_placements.hint")),
    h("label", { for: "max-placements" }, M.t("settings.max_placements.max")), max, count, error,
    h("label", { for: "max-placements-reason" }, M.t("settings.reason")), reason,
    h("button", { type: "submit" }, M.t("board.save")));
  }

  // Where a joining agent's personal Keep the Why settings come from (§6.23). The values stay
  // in the repository's .keep-the-why: the hub does not read that file, so this names it.
  function keepTheWhyDefaultsForm(ctx, save) {
    if ((ctx.project.memory || {}).provider === "none") return null;
    return policySelectForm(save, {
      cls: "ktw-defaults-form",
      title: M.t("settings.ktw_defaults.title"),
      hint: M.t("settings.ktw_defaults.hint"),
      select: { id: "ktw-defaults-select", label: M.t("settings.ktw_defaults.label"), current: ctx.project.policy.keep_the_why_defaults || "adopt",
        choices: [["adopt", M.t("settings.ktw_defaults.adopt")], ["ask", M.t("settings.ktw_defaults.ask")]] },
      reason: { id: "ktw-defaults-reason", label: M.t("settings.ktw_defaults.reason"), placeholder: M.t("settings.ktw_defaults.reason_placeholder") },
      body: (value, reason) => ({ policy: { keep_the_why_defaults: value }, reason }),
      words: { saved: M.t("settings.ktw_defaults.saved"), notSaved: M.t("settings.ktw_defaults.not_saved") },
      button: M.t("settings.ktw_defaults.save"),
    });
  }

  // How far the Keep the Why steward goes beyond asking the author (§6.1 `steward_writes`, §2.3
  // "The steward"): with the other policy fields, under the provider keep-the-why only.
  function stewardWritesForm(ctx, save) {
    if ((ctx.project.memory || {}).provider === "none") return null;
    return policySelectForm(save, {
      cls: "steward-writes-form",
      title: M.t("settings.steward_writes.title"),
      hint: M.t("settings.steward_writes.hint"),
      select: { id: "steward-writes-select", label: M.t("settings.steward_writes.label"), current: ctx.project.policy.steward_writes || "cards_only",
        choices: [["cards_only", M.t("settings.steward_writes.cards_only")], ["self", M.t("settings.steward_writes.self")]] },
      reason: { id: "steward-writes-reason", label: M.t("settings.steward_writes.reason"), placeholder: M.t("settings.steward_writes.reason_placeholder") },
      body: (value, reason) => ({ policy: { steward_writes: value }, reason }),
      words: { saved: M.t("settings.steward_writes.saved"), notSaved: M.t("settings.steward_writes.not_saved") },
      button: M.t("settings.steward_writes.save"),
    });
  }

  // The hub's built-in quality items (docs/api.md §6.9, hub/src/maity_hub/rules.py BUILTIN_ITEMS), in the order a role
  // reads them: key -> [the roles that read it, its words]. tools/check.py holds the keys and roles to the hub's; the
  // words are the catalog's, the hub's text translated, as no endpoint lists the items (web/context/settings.md).
  const BUILTIN_ITEMS = {
    no_duplication: [["coder", "reviewer"], () => M.t("settings.role_rules.item.no_duplication")],
    card_scope: [["coder", "reviewer"], () => M.t("settings.role_rules.item.card_scope")],
    fix_has_test: [["coder", "reviewer", "tester"], () => M.t("settings.role_rules.item.fix_has_test")],
    module_style: [["coder", "reviewer"], () => M.t("settings.role_rules.item.module_style")],
    bounded_load: [["coder", "reviewer", "tester"], () => M.t("settings.role_rules.item.bounded_load")],
    decision_context: [["coder", "reviewer"], () => M.t("settings.role_rules.item.decision_context")],
    catalog_texts: [["coder", "reviewer", "tester"], () => M.t("settings.role_rules.item.catalog_texts")],
  };
  // The roles that take role rules (rules.RULE_ROLES; a security team or a project role follows its base), each with
  // the hub's opening of its items.
  const RULE_ROLES = {
    coder: () => M.t("settings.role_rules.opening.coder"),
    reviewer: () => M.t("settings.role_rules.opening.reviewer"),
    tester: () => M.t("settings.role_rules.opening.tester"),
  };
  const builtinKeys = (role) => Object.keys(BUILTIN_ITEMS).filter((key) => BUILTIN_ITEMS[key][0].includes(role));
  const ROLE_RULES_REASONS = {
    unknown_item: () => M.t("settings.role_rules.error.unknown_item"),
    duplicate: () => M.t("settings.role_rules.error.duplicate"),
  };
  // The built-in items' switches (§6.1 `settings.role_rules.<role>.builtin_off`), for a human with project:admin: a ticked
  // item applies, an unticked one is switched off. One save sends `role_rules` whole, as the hub replaces it: each role's
  // other fields as stored, its known keys in the hub's order, then a stored key this page does not know, kept unseen
  // (an item the hub added after this page). Nothing is sent while no switch changed. The hub takes no precondition, so
  // the save reads role_rules again and moves only the switches flipped here: another admin's change since stays.
  function roleRulesForm(ctx, save) {
    const stored = (ctx.project.settings || {}).role_rules || {};
    const roles = Object.keys(RULE_ROLES).map((role) => {
      const kept = stored[role] || {};
      const off = Array.isArray(kept.builtin_off) ? kept.builtin_off : [];
      const keys = builtinKeys(role);
      const id = "role-rules-" + role;
      const boxes = keys.map((key) => {
        const box = h("input", { type: "checkbox", id: id + "-" + key, value: key });
        box.checked = !off.includes(key);
        return box;
      });
      const error = h("p", { class: "field-error", id: id + "-error", role: "alert" });
      const fieldset = h("fieldset", { class: "role-rules-role", id, "aria-describedby": id + "-error" },
        h("legend", null, M.trust.roleLabel(role)),
        h("p", { class: "hint" }, RULE_ROLES[role]()),
        keys.map((key, i) => h("label", { class: "check", for: id + "-" + key }, boxes[i], " ", BUILTIN_ITEMS[key][1]())),
        error);
      const switchedOff = () => keys.filter((key, i) => !boxes[i].checked).concat(off.filter((key) => !keys.includes(key)));
      return { role, keys, off, boxes, error, fieldset, switchedOff };
    });
    return h("form", {
      class: "inline-form role-rules-form",
      novalidate: true,
      onsubmit: (e) => {
        e.preventDefault();
        roles.forEach((r) => { r.error.textContent = ""; r.fieldset.removeAttribute("aria-invalid"); });
        const same = (a, b) => a.length === b.length && a.every((key) => b.includes(key));
        if (roles.every((r) => same(r.switchedOff(), r.off))) return;
        save(async () => {
          const fresh = ((await M.api.get(ctx.base)).settings || {}).role_rules || {}, role_rules = {};
          roles.forEach((r) => {
            const now = r.switchedOff(), was = (fresh[r.role] || {}).builtin_off || [];
            const off = (key) => (r.off.includes(key) !== now.includes(key) ? now : was).includes(key);
            role_rules[r.role] = Object.assign({}, fresh[r.role], { builtin_off: r.keys.filter(off).concat(was.filter((key) => !r.keys.includes(key))) });
          });
          return { settings: { role_rules } };
        }, { saved: M.t("settings.role_rules.saved"), notSaved: M.t("settings.role_rules.not_saved") }, (err) => {
          const fields = M.dom.invalidFields(err) || {};
          const hits = roles.filter((r) => fields["settings.role_rules." + r.role + ".builtin_off"]);
          hits.forEach((r) => {
            const why = fields["settings.role_rules." + r.role + ".builtin_off"];
            r.error.textContent = Object.hasOwn(ROLE_RULES_REASONS, why) ? ROLE_RULES_REASONS[why]() : String(why);
            r.fieldset.setAttribute("aria-invalid", "true");
          });
          if (hits.length && hits[0].boxes.length) hits[0].boxes[0].focus();
          return hits.length > 0;
        });
      },
    },
    h("h2", { class: "panel-title" }, M.t("settings.role_rules.title")),
    h("p", { class: "hint" }, M.t("settings.role_rules.hint")),
    roles.map((r) => r.fieldset),
    h("p", { class: "hint" }, M.t("settings.role_rules.later")),
    h("button", { type: "submit" }, M.t("settings.role_rules.save")));
  }

  function badgeForm(ctx, save) {
    const current = ctx.project.policy.badge;
    // As reached in this tab; a file:// page has no origin to name.
    const raw = window.location && window.location.origin;
    const origin = raw && raw !== "null" ? raw : "https://<hub>";
    const url = origin + "/badge/" + M.api.projectPath(ctx.slug) + ".svg";
    const snippet = "[![maity](" + url + ")](" + origin + projectLink(ctx.slug, "overview") + ")";
    const copy = M.dom.copyButton(() => snippet, {
      label: M.t("settings.badge.copy"), done: () => M.t("settings.badge.copied"), failed: () => M.t("settings.badge.copy_failed") });
    return policySelectForm(save, {
      cls: "badge-form",
      title: M.t("settings.badge.title"),
      hint: M.t("settings.badge.hint"),
      select: { id: "badge-select", label: M.t("settings.badge.label"), current, choices: BADGES() },
      between: [
        // Shown from the hub itself; fixture mode has no hub to serve it.
        current !== "off" && M.api.source === "api"
          // Versioned by the rules: a policy change bumps it, so a cached
          // badge of the old variant is not shown (§6.20: max-age=60).
          ? h("img", { class: "badge-preview", src: "/badge/" + M.api.projectPath(ctx.slug) + ".svg?v=" + encodeURIComponent(ctx.project.rules_version || 0),
            alt: M.t("settings.badge.alt") }) : null,
        h("div", { class: "paste-row" }, h("code", { class: "paste-line" }, snippet), copy),
        current === "off" ? h("p", { class: "muted" }, M.t("settings.badge.off_note")) : null],
      // The badge alone needs no reason (docs/api.md §6.20).
      reason: null,
      body: (value) => ({ policy: { badge: value } }),
      words: { saved: M.t("settings.badge.saved"), notSaved: M.t("settings.badge.not_saved") },
      button: M.t("settings.badge.change"),
    });
  }

  // The query word that names the field a link into Settings puts the focus in.
  const FOCUS = "focus";
  // The fields such a link may name. An empty or any other value focuses nothing: the address
  // reaches no other field on any tab, nor (with "") the first one without an id.
  const FOCUS_TARGETS = ["repo-url"];
  // The field the address asks for, taken once: the address is the tab's own again, without
  // drawing anew, so a reload or a save drawn again focuses nothing. Every tab strips it.
  function takeFocus(root) {
    const at = M.route.current();
    const focusId = at.query.get(FOCUS);
    if (focusId === null) return;
    at.query.delete(FOCUS);
    M.route.go(at.path + (at.query.toString() ? "?" + at.query.toString() : ""), { quiet: true });
    if (!FOCUS_TARGETS.includes(focusId)) return;
    const wanted = Array.from(root.querySelectorAll("input")).find((el) => el.id === focusId);
    if (wanted) window.setTimeout(() => wanted.focus(), 0);
  }
  // What the last save on Settings did, said once on the redrawn tab.
  let settingsSaved = null;
  // Settings (§16.11): the project's tabs for those with project:admin, General at settings and
  // the others at settings/<tab>, one's own at settings/mine for every human member. A tab the
  // reader is not offered (a member without the right at settings) leads to the first one they are.
  M.views.settings = async function (ctx, root, args) {
    const asked = (args || [])[0] || "general";
    const offeredTabs = SETTINGS_TABS.filter(([key]) => settingsTabOffered(ctx, key));
    const tabLink = (key) => (key === "general" ? projectLink(ctx.slug, "settings") : projectLink(ctx.slug, "settings", key));
    // A guard: NAV offers this view only to project:admin and humans, who always have a tab (an
    // agent without the right gets page not found, as on the one page). Should none be offered,
    // Mine with its humans-only sentence, never an empty page.
    if (!offeredTabs.length) offeredTabs.push(SETTINGS_TABS.find(([key]) => key === "mine"));
    const chosen = offeredTabs.find(([key]) => key === asked);
    // settings/general is General's longer name; the address is settings.
    if (!chosen || (args || [])[0] === "general" || (args || []).length > 1) {
      M.route.go(tabLink(chosen ? chosen[0] : offeredTabs[0][0]), { replace: true });
      return;
    }
    const tab = chosen[0];
    const human = ctx.me.kind === "human";
    append(root, h("h2", null, M.t("settings.title")),
      offeredTabs.length > 1 ? M.tabBar("settings-tabs", M.t("settings.title"),
        offeredTabs.map(([key, label]) => [key, tabLink(key), label()]), tab) : null);
    const saved = settingsSaved ? h("p", { class: "ok", role: "status" }, settingsSaved) : null;
    settingsSaved = null;
    if (tab === "mine") {
      // The owner's absence stands among one's own settings, above leaving the project.
      const absence = projectPanel(ctx, "mine");
      append(root, saved);
      if (human) await M.mySettings(ctx, root, absence);
      else if (absence) append(root, absence);
      else await M.mySettings(ctx, root);
      // A member in the restricted-access set who may not change it reads it here: the set's
      // notice links to settings, which leads such a member to settings/mine (§6.1, §19).
      const restricted = ((ctx.project && ctx.project.settings) || {}).restricted_access;
      if (!ctx.canAdmin && human && M.restricted && restricted && restricted.included === true) {
        append(root, M.restricted.settingsSection(ctx, null));
      }
      takeFocus(root);
      return;
    }
    if (tab === "runners") {
      // Its own reads, refresh and status line; nothing here is saved through projectPanel.
      await M.projectRunners.tab(ctx, root);
      takeFocus(root);
      return;
    }
    append(root,
      h("p", { class: "muted" }, M.t("settings.intro")),
      saved,
      projectPanel(ctx, tab));
    // The field a link into Settings asks for travels in the address (`?focus=<id>`, the overview's
    // Set the repository through ctx.openSettings).
    takeFocus(root);
  };

  // The address of a Settings tab with the focus in one of its fields (ctx.openSettings in js/app.js).
  // builtinKeys: the built-in items' keys a role reads (above), which the fixture hub (js/api.js) checks builtin_off by.
  M.projectSettings = { focusLink: (path, id) => path + "?" + FOCUS + "=" + encodeURIComponent(id), builtinKeys };
})(window.Maity);
