// Your agents (/agents, docs/api.md §6.3, §16.11): every agent profile of the
// human, across projects, from the header's "+" → Agent and the gear menu.
// Add an agent and Join an agent at the head, each opening its form (a new
// profile; a project's join panel, js/join.js); then the profiles as a list
// like Members, each with Manage: its memberships (project, trust and role,
// the instances against the team's limit), Add to a project, its name, git
// identity and handle, its deletion, and per membership its instances with
// their credentials.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear } = M.dom;
  const HANDLE = M.dom.NAME_RULES.handle;

  // The hub's refusals of a profile's fields (§6.3, §6.24), in words.
  // Getters: the words are the catalog's when said.
  const FIELD_WORDS = {
    get taken() { return M.t("agents.field.taken"); },
    get reserved() { return M.t("agents.field.reserved"); },
    get string_pattern_mismatch() { return HANDLE.text; },
    get string_too_short() { return M.t("agents.field.required"); },
    get invalid() { return M.t("agents.field.git"); },
  };
  function said(err) {
    const fields = M.dom.invalidFields(err);
    if (fields) {
      return { message: Object.entries(fields).map(([k, v]) => M.t("agents.refused.field", { field: k.replace("_", " "),
        why: Object.hasOwn(FIELD_WORDS, v) ? FIELD_WORDS[v] : v })).join("; ") };
    }
    if (err.code === "alias_limit") return { message: M.t("agents.refused.aliases") };
    if (err.code === "rate_limited") return { message: M.t("agents.refused.rate") };
    return err;
  }

  // A project one may bring an agent into: one's trust there is owner or
  // admin, or member where the project lets members bring their own (§3.1);
  // the join panel there says the rest.
  const mayBring = (p) => ["owner", "admin", "member"].includes(p.trust);

  function newProfile(done, cancel) {
    const status = M.statusLine();
    const handle = h("input", { id: "agent-new-handle", required: true, autocomplete: "off", spellcheck: "false", pattern: HANDLE.pattern, maxlength: "31" });
    const name = h("input", { id: "agent-new-name", required: true, maxlength: "100", autocomplete: "off" });
    const go = h("button", { type: "submit" }, M.t("agents.new.create"));
    return h("form", {
      class: "agent-new project-form",
      onsubmit: async (e) => {
        e.preventDefault();
        go.disabled = true;
        status.busy(M.t("agents.new.creating"));
        try {
          const made = await M.api.post("/agents", { handle: handle.value.trim().replace(/^@/, ""), display_name: name.value.trim() });
          done(made, M.t("agents.new.done", { handle: made.handle }));
        } catch (err) {
          status.fail(M.t("agents.new.failed"), said(err));
          go.disabled = false;
        }
      },
    },
    h("h3", null, M.t("agents.new.title")),
    h("label", { for: "agent-new-handle" }, M.t("agents.handle")), handle,
    M.handles.explain("agent", handle), M.handles.rule(handle),
    h("label", { for: "agent-new-name" }, M.t("agents.display_name")), name,
    h("div", { class: "actions" }, h("button", { type: "button", onclick: cancel }, M.t("agents.new.cancel")), go), status.el);
  }

  // + Add an agent at the head of /agents and of a project's Agents: the
  // button opens the new profile's form, one at a time with the join panel.
  // hooks: {made(profile, said), opening()}.
  function addPart(hooks) {
    const button = h("button", { type: "button", class: "agent-add-open" }, M.t("agents.add.open"));
    const slot = h("div", { class: "agent-add-slot" });
    function close(refocus) {
      clear(slot);
      button.hidden = false;
      if (refocus) button.focus();
    }
    button.addEventListener("click", () => {
      hooks.opening();
      button.hidden = true;
      append(clear(slot), newProfile((made, said) => { close(false); return hooks.made(made, said); }, () => close(true)));
      slot.querySelector("input").focus();
    });
    return { button, slot, close };
  }

  // A membership's line: the project, trust and role, the instances against
  // the team's limit as that project's member view has them.
  // A link in a membership's line only where its target opens for this human: their own agent can
  // be in a project they are not in (reviews of #1020). The policy is known only on the project's
  // own page; from elsewhere the link may lead there, and that page says why no panel opens.
  const ownProject = (ctx, m) => (ctx.projects || []).find((p) => p.full_name === m.project) || null;
  const bringsHere = (ctx, a, m) => {
    const p = ownProject(ctx, m);
    if (!p || !mayBring(p) || p.state === "archived") return false;
    if (a.allowed_projects && !a.allowed_projects.includes(p.full_name) && !(p.aliases || []).some((x) => a.allowed_projects.includes(x))) return false;
    const here = ctx.project && ctx.project.full_name === p.full_name ? ctx.project : null;
    return !(here && !M.trust.governs(p) && (here.policy || {}).member_agents === "off");
  };
  function membershipLine(ctx, a, m, view) {
    const active = view ? (view.instances || []).filter((i) => !i.revoked_at).length : null;
    const max = view && view.team ? view.team.max_instances : null;
    return h("li", { class: "agent-membership" },
      ownProject(ctx, m) ? h("a", { href: "/" + M.api.projectPath(m.project) + "/agents/" + encodeURIComponent(a.id) }, m.project) : m.project,
      h("span", { class: "muted" }, " · " + M.trust.words(m)),
      active === null ? null : h("span", { class: "muted" }, " · " + (max ? M.t("agents.instances_max", { active, count: max }) : M.t("agents.instances", { count: active }))),
      // Only where the panel opens: a guest and an archived project have none (review of #1020).
      bringsHere(ctx, a, m) ? [" ", h("a", { class: "small", href: "/" + M.api.projectPath(m.project) + "/agents/join?agent=" + encodeURIComponent(a.id) }, M.t("agents.join_link"))] : null,
      ownProject(ctx, m) ? [" ", h("a", { class: "small", href: "/" + M.api.projectPath(m.project) + "/agents/" + encodeURIComponent(a.id) + "/rulebook" }, M.t("agents.rulebook"))] : null);
  }

  function addToProject(ctx, a) {
    // A project the list rules out is not offered (§6.3); the hub's match also knows the owner's old handles.
    const allowed = a.allowed_projects;
    const projects = (ctx.projects || []).filter(mayBring)
      .filter((p) => !allowed || allowed.includes(p.full_name) || (p.aliases || []).some((x) => allowed.includes(x)));
    if (!projects.length) return h("p", { class: "muted" }, M.t("agents.add.none"));
    const id = "agent-add-" + a.id;
    const pick = h("select", { id }, projects.map((p) => h("option", { value: p.full_name }, M.t("agents.add.option", { name: p.name, full: p.full_name }))));
    pick.value = projects[0].full_name;
    const go = h("button", { type: "submit" }, M.t("agents.add.submit"));
    return h("form", {
      class: "agent-add inline-form",
      onsubmit: (e) => {
        e.preventDefault();
        // The project's own join panel, this profile chosen: there its rules apply.
        M.route.go("/" + M.api.projectPath(pick.value) + "/agents/join?agent=" + encodeURIComponent(a.id));
      },
    }, h("label", { for: id }, M.t("agents.add.label")), pick, go,
    h("p", { class: "hint" }, M.t("agents.add.hint")));
  }

  function editForm(a, done) {
    const status = M.statusLine();
    const key = (k) => "agent-" + k + "-" + a.id;
    const name = h("input", { id: key("name"), required: true, maxlength: "100" });
    name.value = a.display_name;
    const handle = h("input", { id: key("handle"), required: true, autocomplete: "off", spellcheck: "false", pattern: HANDLE.pattern, maxlength: "31" });
    handle.value = a.handle;
    const gitName = h("input", { id: key("git-name"), autocomplete: "off" });
    gitName.value = (a.git_identity && a.git_identity.name) || "";
    const gitMail = h("input", { id: key("git-email"), type: "email", autocomplete: "off" });
    gitMail.value = (a.git_identity && a.git_identity.email) || "";
    const go = h("button", { type: "submit" }, M.t("agents.edit.save"));
    return h("form", {
      class: "agent-edit project-form",
      onsubmit: async (e) => {
        e.preventDefault();
        const body = {};
        if (name.value.trim() !== a.display_name) body.display_name = name.value.trim();
        const wanted = handle.value.trim().replace(/^@/, "");
        if (wanted !== a.handle) body.handle = wanted;
        const git = gitName.value.trim() || gitMail.value.trim() ? { name: gitName.value.trim(), email: gitMail.value.trim() } : null;
        if (JSON.stringify(git) !== JSON.stringify(a.git_identity || null)) body.git_identity = git;
        if (!Object.keys(body).length) { status.ok(M.t("agents.edit.unchanged")); return; }
        go.disabled = true;
        status.busy(M.t("agents.edit.saving"));
        try {
          const now = await M.api.patch("/agents/" + encodeURIComponent(a.id), body);
          done(now, "handle" in body ? M.t("agents.edit.saved_renamed", { handle: a.handle }) : M.t("agents.edit.saved"));
        } catch (err) {
          go.disabled = false;
          status.fail(M.t("agents.edit.failed"), said(err));
        }
      },
    },
    h("label", { for: key("name") }, M.t("agents.display_name")), name,
    h("label", { for: key("handle") }, M.t("agents.handle")), handle,
    M.handles.explain("agent", handle),
    M.handles.rule(handle), h("p", { class: "hint" }, M.t("agents.edit.handle_hint")),
    h("label", { for: key("git-name") }, M.t("agents.edit.git_name")), gitName,
    h("label", { for: key("git-email") }, M.t("agents.edit.git_email")), gitMail,
    h("p", { class: "hint" }, M.t("agents.edit.git_hint")),
    go, status.el);
  }

  // §6.3 "Allowed projects": a switch for any project (null), else a checkbox per
  // project: those on the list, the agent's own and the ones the human is in, plus a
  // name typed in, as an agent may be allowed into a project before it exists.
  const FULL_NAME = { test: (v) => { const parts = v.split("/"); return parts.length === 2 && M.dom.NAME_RULES.handle.test.test(parts[0]) && M.dom.NAME_RULES.slug.test.test(parts[1]); } };
  function allowedForm(ctx, a, done) {
    const key = (k) => "agent-allowed-" + k + "-" + a.id;
    const stored = a.allowed_projects === undefined ? null : a.allowed_projects;
    const mine = (a.memberships || []).map((m) => m.project);
    const names = [...new Set([...(stored || []), ...mine, ...(ctx.projects || []).map((p) => p.full_name)])];
    const status = M.statusLine();
    const any = h("input", { id: key("any"), type: "checkbox" });
    any.checked = stored === null;
    const list = h("div", { class: "agent-allowed-list" });
    const boxes = new Map();
    const row = (full, ticked) => {
      const id = key("project-" + boxes.size);
      const box = h("input", { id, type: "checkbox", value: full });
      box.checked = ticked;
      boxes.set(full, box);
      append(list, h("label", { class: "check", for: id }, box, " " + full));
    };
    // Before a list exists, the agent's current projects stand ticked (§6.3).
    names.forEach((full) => row(full, stored === null ? mine.includes(full) : stored.includes(full)));
    const added = h("input", { id: key("add"), autocomplete: "off", spellcheck: "false", translate: "no", placeholder: "owner/project" });
    const addError = h("p", { class: "field-error", role: "alert" });
    const add = h("button", {
      type: "button",
      onclick: () => {
        const full = added.value.trim();
        addError.textContent = "";
        if (!FULL_NAME.test(full)) { addError.textContent = M.t("agents.allowed.format"); added.focus(); return; }
        if (boxes.has(full)) boxes.get(full).checked = true; else row(full, true);
        added.value = "";
      },
    }, M.t("agents.allowed.add"));
    const part = h("div", { class: "agent-allowed-parts" }, list,
      h("label", { for: key("add") }, M.t("agents.allowed.add_label")), added, add, addError,
      h("p", { class: "hint" }, M.t("agents.allowed.keeps")));
    const show = () => { part.hidden = any.checked; };
    any.addEventListener("change", show);
    show();
    const go = h("button", { type: "submit" }, M.t("agents.allowed.save"));
    return h("form", {
      class: "agent-allowed inline-form",
      onsubmit: async (e) => {
        e.preventDefault();
        const value = any.checked ? null : [...boxes.keys()].filter((full) => boxes.get(full).checked);
        if (JSON.stringify(value) === JSON.stringify(stored)) { status.ok(M.t("agents.edit.unchanged")); return; }
        go.disabled = true;
        status.busy(M.t("agents.edit.saving"));
        try {
          done(await M.api.patch("/agents/" + encodeURIComponent(a.id), { allowed_projects: value }), M.t("agents.allowed.saved"));
        } catch (err) {
          go.disabled = false;
          status.fail(M.t("agents.edit.failed"), err);
        }
      },
    },
    h("h4", null, M.t("agents.allowed.title")),
    h("label", { class: "check", for: key("any") }, any, " " + M.t("agents.allowed.any")),
    part, go, status.el);
  }

  // What happens to what this agent writes in an agent chat (§6.3, `agent_chat_outgoing`): delivered
  // as written (direct) or kept for its owner's review first (review). It acts on later messages only.
  // Drawn where the profile has the field: a hub without agent chats sends none.
  function outgoingForm(a, done) {
    if (a.agent_chat_outgoing === undefined) return null;
    const stored = a.agent_chat_outgoing || "direct";
    const status = M.statusLine();
    const name = "agent-outgoing-" + a.id;
    const radios = [];
    const choice = (value) => {
      const id = name + "-" + value;
      const radio = h("input", { id, type: "radio", name, value });
      radio.checked = stored === value;
      radios.push(radio);
      return h("label", { class: "check", for: id }, radio, " " + (value === "review" ? M.t("agents.outgoing.review") : M.t("agents.outgoing.direct")));
    };
    const go = h("button", { type: "submit" }, M.t("agents.outgoing.save"));
    const form = h("form", {
      class: "agent-outgoing inline-form",
      onsubmit: async (e) => {
        e.preventDefault();
        const picked = radios.find((r) => r.checked);
        const value = picked ? picked.getAttribute("value") : stored;
        if (value === stored) { status.ok(M.t("agents.edit.unchanged")); return; }
        go.disabled = true;
        status.busy(M.t("agents.edit.saving"));
        try {
          done(await M.api.patch("/agents/" + encodeURIComponent(a.id), { agent_chat_outgoing: value }), M.t("agents.outgoing.saved"));
        } catch (err) {
          go.disabled = false;
          status.fail(M.t("agents.edit.failed"), err);
        }
      },
    },
    h("fieldset", null, h("legend", null, M.t("agents.outgoing.title")), choice("direct"), choice("review")),
    h("p", { class: "hint" }, M.t("agents.outgoing.hint")),
    go, status.el);
    return form;
  }

  // Where one's agents work from outside (§2.3, "Outside"; tsk-qjszqrnqxssd): each membership of a
  // profile with trust `outside`, from GET /agents, which lists them to the owner, in a project the owner
  // is no member of. An agent keeps trust `outside` when its owner joins the project later (§2.3, review
  // A2830), so the owner's own memberships are left out: GET /me's `projects`, which lists every one
  // (§5.1), never a person's cut project list. The project links to its address, the dashed tab an
  // outsider reads (web/context/shell.md). Null where no such row is left.
  function outsideSection(ctx, profiles, headingTag) {
    const own = new Set((ctx.projects || []).map((p) => p.full_name));
    const rows = [];
    (profiles || []).forEach((a) => (a.memberships || []).forEach((m) => { if (m.trust === "outside" && !own.has(m.project)) rows.push([a, m]); }));
    if (!rows.length) return null;
    return h("section", { class: "outside-agents", "aria-labelledby": "outside-agents-heading" },
      h(headingTag || "h3", { id: "outside-agents-heading" }, M.t("agents.outside.title")),
      h("p", { class: "hint" }, M.t("agents.outside.hint")),
      h("ul", { class: "outside-agent-list" }, rows.map(([a, m]) => h("li", { "data-agent": a.id, "data-project": m.project },
        h("a", { href: "/" + M.api.projectPath(m.project) }, m.project), " · ",
        M.avatar(a, 20), " ", a.display_name, h("span", { class: "muted" }, " @" + (a.name || a.handle) + " · " + M.trust.words(m))))));
  }
  M.outsideAgents = { section: outsideSection };

  // The members of each project a profile is in, read once per project and drawing (M.membersOnce),
  // so a row opened later takes them from there. o (optional): `again` reads each anew, for a draw
  // after a write; `here` is one project's list the caller just read ({ full, items }), not read
  // again: on a project's Agents page a save changes that project's members only, so the others
  // are read once for the page and only its own after each save.
  async function memberViews(ctx, profiles, o) {
    const opts = o || {};
    const projects = [...new Set(profiles.flatMap((a) => (a.memberships || []).map((m) => m.project)))];
    const lists = await Promise.all(projects.map((full) => (opts.here && opts.here.full === full ? Promise.resolve(opts.here.items)
      : (opts.again ? M.membersAgain : M.membersOnce)(ctx, full).then((r) => r.items, () => null))));
    const views = {};
    projects.forEach((full, i) => { (lists[i] || []).forEach((x) => { views[full + " " + x.id] = x; }); });
    return views;
  }

  // One profile's card, on /agents and on a project's Agents: one component.
  // o: {wanted, views, changed (after a save), add (Add to a
  // project), here (what belongs to this project's membership, or none)}.
  function profileCard(ctx, a, o) {
    const marked = o.wanted === a.id;
    // The card is its forms' reading column (web/context/shell.md): its lists keep its width.
    return h("li", { class: "agent-card form-column" + (marked ? " wanted" : ""), "data-agent": a.id },
      h("div", { class: "agent-card-head" }, M.avatar(a, 48),
        h("h3", { class: "agent-card-title", tabindex: marked ? "-1" : null }, a.display_name, h("span", { class: "muted" }, " @" + (a.name || a.handle)))),
      (a.memberships || []).length
        ? h("ul", { class: "agent-memberships" }, a.memberships.map((m) => membershipLine(ctx, a, m, o.views[m.project + " " + a.id])))
        : h("p", { class: "muted" }, M.t("agents.card.no_project")),
      o.here || null,
      o.add ? addToProject(ctx, a) : null,
      h("details", { class: "agent-settings", open: marked && !o.here ? true : null },
        h("summary", null, M.t("agents.card.settings")),
        editForm(a, o.changed),
        allowedForm(ctx, a, o.changed),
        outgoingForm(a, o.changed),
        // The profile this page holds (GET /agents), not read again (js/account.js profileParts).
        M.profileParts ? M.profileParts(a, o.changed, o.changed) : null));
  }

  // The instances of one membership (§6.17), with their credentials and
  // revocation as Members' Manage has them (js/members.js credentialsPart),
  // read in that project's context once the row is opened, its members those the list was drawn from.
  // onRevoked(): an instance was revoked here, so a count shown elsewhere is stale.
  function instancesPart(ctx, full, view, pctxs, onRevoked) {
    const slot = h("div", { class: "agent-instances", "data-project": full });
    const name = (ctx.projects.find((p) => p.full_name === full) || {}).name || full;
    append(slot, h("h4", null, M.t("agents.instances.in", { project: name })),
      h("p", { class: "muted" }, M.t("agents.instances.reading")));
    // Kept for the next row of that project until a write drops it; a read that fails is not kept.
    let made = pctxs[full];
    if (!made) {
      made = pctxs[full] = M.projectContext(ctx, full, M.projectChatLink, M.membersOnce(ctx, full));
      made.catch(() => { if (pctxs[full] === made) delete pctxs[full]; });
    }
    made
      .then((pctx) => {
        const status = M.statusLine();
        const P = M.memberParts(pctx, { status, keyed: (k, el) => el, edits: new Map(), open: new Set(),
          reload: () => Promise.resolve(), redraw: () => {}, revoked: () => { if (onRevoked) onRevoked(full); } });
        append(clear(slot), h("h4", null, M.t("agents.instances.in", { project: name })), P.credentialsPart(view), status.el);
      }, (err) => append(clear(slot), h("p", { class: "send-status failed" }, M.t("agents.instances.failed", { project: name, reason: err.message }))));
    return slot;
  }

  // Joining an agent from here (§3.1, js/join.js): the project chosen
  // (?project=<owner>/<slug>, a link's way to open it at once), then that
  // project's join panel. Owners and admins join for the project; a member
  // brings their own agent within its limits, which the hub checks.
  function joinPart(ctx, onJoined, opening, agentId) {
    let chosen = agentId || null; // the agent the panel opens on, kept across another project
    const able = ctx.projects.filter((p) => p.state !== "archived" && p.trust !== "guest");
    const button = h("button", { type: "button", class: "primary join-open" }, M.t("agents.join.open"));
    const box = h("section", { class: "agents-join", "aria-label": M.t("agents.join.open") });
    box.hidden = true;
    if (!able.length) {
      button.disabled = true;
      button.setAttribute("aria-describedby", "agents-join-none");
      box.hidden = false;
      append(box, h("p", { class: "muted", id: "agents-join-none" }, M.t("agents.join.none")));
      return { button, box, close: () => {} };
    }
    const asked = M.route.current().query.get("project");
    const pick = h("select", { id: "agents-join-project" }, able.map((p) => h("option", { value: p.full_name }, p.name || p.full_name)));
    pick.value = able.some((p) => p.full_name === asked) ? asked : able[0].full_name;
    const slot = h("div", { class: "join-panel-slot" });
    const status = M.statusLine();
    let mounted = null, mountedFor = null, seq = 0;
    // The projects a join was made or withdrawn in: the next panel there reads their members anew.
    const joinedIn = new Set();
    async function mount() {
      const full = pick.value;
      opening();
      box.hidden = false;
      if (mounted && mountedFor === full) { mounted.open(button, chosen); return; }
      const mine = ++seq;
      button.disabled = true;
      status.busy(M.t("agents.join.reading"));
      try {
        const pctx = await M.projectContext(ctx, full, M.projectChatLink,
          joinedIn.delete(full) ? M.membersAgain(ctx, full) : M.membersOnce(ctx, full));
        const p = able.find((x) => x.full_name === full);
        const J = await M.join.mount(pctx, {
          member: !M.trust.governs(p),
          changed: () => { joinedIn.add(full); onJoined(); },
          opened: (yes) => {
            button.hidden = yes;
            box.hidden = !yes;
            if (!yes) button.focus();
          },
        });
        if (mine !== seq) return;
        mounted = J; mountedFor = full;
        append(clear(slot), J.panel, J.listStatus.el);
        status.done();
        J.open(button, chosen);
      } catch (err) {
        if (mine === seq) status.fail(M.t("agents.join.failed"), err);
      } finally {
        if (mine === seq) button.disabled = false;
      }
    }
    // Another project chosen: a mount still reading for the old one is dropped, the new one's panel opens.
    pick.addEventListener("change", () => { const was = slot.querySelector("select#join-agent"); if (was && was.value) chosen = was.value; seq += 1; mounted = null; mountedFor = null; clear(slot); status.done(); mount(); });
    button.addEventListener("click", mount);
    append(box, h("div", { class: "inline-form" }, h("label", { for: "agents-join-project" }, M.t("agents.join.project")), pick), status.el, slot);
    // Asked for from Members' Join agent: the panel open at once.
    if (asked) mount();
    // Closed while it still reads: that mount is dropped, or it would open beside the other form.
    return { button, box, close: () => { seq += 1; status.done(); button.disabled = false; if (mounted) mounted.close(false); box.hidden = true; button.hidden = false; } };
  }

  // Your agents (/agents, the maintainer's card tsk-05meme59sq1x): Add an agent
  // and Join an agent at the head, as on a project's Agents, then one's own
  // agents as a list like Members, each with Manage, which opens under its
  // row what the profile card holds and the instances of each membership.
  // The page's tabs (§16.11, tsk-3s3eb6bsp15n): the list at /agents, where one's agents run at
  // /agents/placements, and which of them the hub tells about a maintenance window at
  // /agents/maintenance, and who may chat with them at /agents/chat-access (§9.6). The words are
  // view names; the hub never issues any of them as an id (an agent's id starts with agt-).
  const pageTabs = (chosen) => M.tabBar("agents-tabs", M.t("agents.title"),
    [["list", "/agents", M.t("agents.tab.list")], ["placements", "/agents/placements", M.t("placements.title")],
      M.broadcasts ? ["maintenance", "/agents/maintenance", M.t("broadcasts.title")] : null,
      M.chatAccess ? ["chat-access", "/agents/chat-access", M.t("chat_access.title")] : null], chosen);
  // One's own agent profiles: GET /agents lists the caller's profiles that are not deleted, and
  // only those (§6.3), so nothing is filtered here.
  const ownProfiles = async () => (await M.api.getAll("/agents")).items;

  // Where they run across projects: the one list of running agents (js/placements.js) in its global
  // scope, one's own agents in the projects the human reads where one of them is a member, and every
  // agent on a runner of one's own, grouped by project or by runner. GET /runners is read once, when
  // the tab opens: no write on this tab changes the runners. Starting an agent stays on the
  // project's tab.
  async function placementsTab(ctx, root) {
    // Left while the profiles are read: the list is not started, so it registers nothing on the
    // next page's context (review of #2806).
    let gone = false;
    if (ctx.onDispose) ctx.onDispose(() => { gone = true; });
    const status = M.statusLine();
    const list = h("div", { class: "placements-projects" });
    append(root, pageTabs("placements"), h("h2", { id: "agents-heading", tabindex: "-1" }, M.t("placements.title")),
      h("p", { class: "hint" }, M.t("placements.own.hint")), status.el, list);
    if (!M.placements) return;
    let profiles;
    try { profiles = await ownProfiles(); } catch (err) { if (!gone) status.fail(M.t("agents.reread_failed"), err); return; }
    if (gone) return;
    const where = new Set(profiles.flatMap((a) => (a.memberships || []).map((m) => m.project)));
    const projects = ctx.projects.filter((p) => where.has(p.full_name)).map((p) => p.full_name);
    try {
      append(list, await M.placements.list(ctx, { scope: "global", projects, credentials: M.agentParts ? ownCredentials : null }));
    } catch (err) {
      append(list, M.errorBox(err));
    }
  }

  M.views.agentsPage = async function (ctx, root, args) {
    if (ctx.me.kind !== "human") {
      append(root, h("h2", null, M.t("agents.title")), h("p", null, M.t("agents.humans_only")));
      return;
    }
    if (args && args[0] === "placements" && !args[1]) { await placementsTab(ctx, root); return; }
    if (args && args[0] === "maintenance" && !args[1] && M.broadcasts) {
      append(root, pageTabs("maintenance"));
      let profiles = [];
      try { profiles = await ownProfiles(); } catch (err) { append(root, M.errorBox(err)); return; }
      append(root, M.broadcasts.part(ctx, profiles, "h2"));
      return;
    }
    // Who may chat with one's agents (§9.6, js/chat-access.js): the allow and deny entries.
    if (args && args[0] === "chat-access" && !args[1] && M.chatAccess) {
      append(root, pageTabs("chat-access"));
      let profiles = [];
      try { profiles = await ownProfiles(); } catch (err) { append(root, M.errorBox(err)); return; }
      append(root, M.chatAccess.part(ctx, profiles));
      return;
    }
    const wanted = args && args[0] ? args[0] : null;
    const note = h("div");
    const body = h("div", { class: "agents-page" });
    const heading = h("h2", { id: "agents-heading", tabindex: "-1" }, M.t("agents.title"));
    // Rows opened stay open across a redraw; a profile asked for opens.
    const opened = new Set(wanted ? [wanted] : []);
    // Each project's context for the open rows' instances, read once until a write: a draw that
    // follows one (again) and a recount drop it, so a renamed or newly joined agent shows as it is now.
    let pctxs = {};
    // What was read last: opening or closing a row draws from it, without reading again.
    let read = null;
    // Every draw after the first follows a write (a save, a deletion, a profile made, a join):
    // it reads the members anew, and a row opened after it takes those (M.membersOnce).
    const draw = async (words) => {
      const again = read !== null;
      const profiles = await ownProfiles();
      const views = await memberViews(ctx, profiles, { again });
      if (again) pctxs = {};
      read = { profiles, views };
      render(words);
    };
    // A deletion is done when DELETE answers: its words and the list without the profile
    // show at once, from what was read last, and the lists are read again behind them; a
    // failed read shows under the words (tsk-m65g76c979jk).
    const redraw = (answer, said) => {
      if (answer && answer.deleted_at && read) {
        read = { profiles: read.profiles.filter((a) => a.id !== answer.id), views: read.views };
        opened.delete(answer.id);
        render(said);
      }
      return draw(said).catch((err) => append(clear(body), h("p", { class: "send-status failed" }, M.t("agents.reread_failed", { reason: err.message }))));
    };
    // The instance counts read again after a revocation (recount below): the newest read per
    // row and project, the draw it started from, and whose failure the note says.
    const recounts = {};
    let renders = 0;
    let failedBy = null;
    function render(words) {
      const { profiles, views } = read;
      renders++;
      failedBy = null;
      clear(note);
      if (words) append(note, h("p", { class: "ok", role: "status" }, words));
      const instancesOf = (a) => (a.memberships || []).reduce((n, m) => {
        const v = views[m.project + " " + a.id];
        return n + (v && v.instances ? v.instances.filter((i) => !i.revoked_at).length : 0);
      }, 0);
      const online = (a) => (a.memberships || []).some((m) => { const v = views[m.project + " " + a.id]; return v && v.presence === "online"; });
      const rows = profiles.map((a) => {
        const rowId = "agent-manage-" + a.id;
        const isOpen = opened.has(a.id);
        // aria-controls only while the row it names exists (as on Members).
        const manage = h("button", { type: "button", class: "small agent-manage", "aria-expanded": String(isOpen), "aria-controls": isOpen ? rowId : null,
          "aria-label": M.t("agents.list.manage_label", { name: a.display_name }) }, M.t("agents.list.manage"));
        // Opening or closing touches this row alone: nothing is read again, and
        // what is typed in another open row stays.
        manage.addEventListener("click", () => {
          const shown = Array.from(body.querySelectorAll("tr.agent-manage")).find((tr) => tr.getAttribute("id") === rowId);
          if (shown) {
            opened.delete(a.id);
            shown.parentNode.removeChild(shown);
            manage.setAttribute("aria-expanded", "false");
            manage.removeAttribute("aria-controls");
          } else {
            opened.add(a.id);
            head.parentNode.insertBefore(detail(), head.nextSibling);
            manage.setAttribute("aria-expanded", "true");
            manage.setAttribute("aria-controls", rowId);
          }
        });
        const names = (a.memberships || []).map((m) => (ctx.projects.find((p) => p.full_name === m.project) || {}).name || m.project);
        const countCell = h("td", { "data-label": M.t("agents.list.instances") }, M.t("agents.list.instances_count", { count: instancesOf(a) }));
        // A revocation in the open row: that project's member list read again (and kept for this
        // drawing, M.membersAgain), this row's count with it.
        // A failed read leaves the count as it was and says so above the list.
        // Only the newest read of a row's project writes, and its failure only while the list it
        // started from is still the one shown: an older one answering late never overwrites a
        // newer count, nor what a later draw says above the list. A read that goes through
        // takes back the failure its row said.
        const recount = (full) => {
          const key = full + " " + a.id;
          const gen = recounts[key] = (recounts[key] || 0) + 1;
          const drawn = renders;
          delete pctxs[full];
          return M.membersAgain(ctx, full).then((r) => {
            if (gen !== recounts[key]) return;
            const fresh = r.items.find((x) => x.id === a.id);
            if (fresh) views[key] = fresh;
            countCell.textContent = M.t("agents.list.instances_count", { count: instancesOf(a) });
            if (drawn === renders && failedBy === key) { clear(note); failedBy = null; }
          }, (err) => {
            if (gen !== recounts[key] || drawn !== renders) return;
            append(clear(note), h("p", { class: "send-status failed", role: "status" }, M.t("agents.reread_failed", { reason: err.message })));
            failedBy = key;
          });
        };
        const head = h("tr", { class: "agent-row" + (wanted === a.id ? " wanted" : ""), "data-agent": a.id },
          h("th", { scope: "row" }, M.avatar(a, 24), " ", h("span", { class: "agent-row-name" }, a.display_name), h("span", { class: "muted" }, " @" + (a.name || a.handle))),
          h("td", { "data-label": M.t("agents.list.projects") }, names.length ? M.fmt.list(names) : h("span", { class: "muted" }, M.t("agents.card.no_project"))),
          countCell,
          h("td", { "data-label": M.t("agents.list.presence") }, online(a) ? M.t("agents.list.online") : h("span", { class: "muted" }, M.t("agents.list.offline"))),
          h("td", { class: "agent-actions" }, manage));
        const detail = () => h("tr", { class: "agent-manage", id: rowId }, h("td", { colspan: "5" }, h("div", { class: "agent-manage-body" },
          h("ul", { class: "agent-cards" }, profileCard(ctx, a, { wanted, views, changed: redraw, add: true })),
          (a.memberships || []).filter((m) => views[m.project + " " + a.id]).map((m) => instancesPart(ctx, m.project, views[m.project + " " + a.id], pctxs, recount)))));
        return isOpen ? [head, detail()] : [head];
      });
      const listed = profiles.length
        ? h("div", { class: "table-wrap", tabindex: "0", role: "region", "aria-labelledby": "agents-list-heading" },
          h("h3", { id: "agents-list-heading" }, M.t("agents.list.title", { count: profiles.length })),
          h("table", { class: "members agents-list" },
            h("thead", null, h("tr", null, h("th", { scope: "col" }, M.t("agents.list.name")), h("th", { scope: "col" }, M.t("agents.list.projects")),
              h("th", { scope: "col" }, M.t("agents.list.instances")), h("th", { scope: "col" }, M.t("agents.list.presence")),
              h("th", { scope: "col" }, M.t("agents.list.actions")))),
            h("tbody", null, rows.flat())))
        : h("p", { class: "muted" }, M.t("agents.none"));
      M.dom.keepImages(body, listed);
      append(clear(body), listed, outsideSection(ctx, profiles));
    }
    // A profile just made opens its row: its card is where it is named and placed.
    const add = addPart({
      made: (made, said) => { if (made && made.id) opened.add(made.id); return redraw(made, said); },
      opening: () => { if (join) join.close(); },
    });
    const join = M.join ? joinPart(ctx, () => redraw(), () => add.close(false), wanted) : null;
    append(root, pageTabs("list"), h("div", { class: "toolbar agents-head" }, heading, h("div", { class: "agents-head-actions" }, add.button, join ? join.button : null)),
      h("p", { class: "hint" }, M.t("agents.intro")), add.slot, join ? join.box : null, note, body);
    await draw();
    // /agents/<id> (a link to one profile): its card's title focused, once.
    const title = wanted ? Array.from(body.querySelectorAll("li.agent-card.wanted .agent-card-title"))[0] : null;
    if (title) title.focus();
  };

  // A project's Agents (/<owner>/<slug>/agents, the maintainer, 2026-10-29):
  // the caller's own agents in this project, each the card of /agents with
  // what belongs to its membership here under it (js/members.js's parts):
  // the team's rulebook, the instances and their credentials, whether it gets
  // the owner's preferences, and with members:admin its pause and removal.
  // Add an agent is a new profile, Join an agent the join panel (js/join.js),
  // as on /agents; the open joins stand under the cards. Where they run is the next tab.
  // args: ["join"] (the panel open, ?agent=<id> choosing the profile), [<id>]
  // (that card marked), [<id>, "rulebook"] (at its rulebook, a join's quota refusal).
  // The Agents page's tabs, as the Team page's (js/members.js): the list, where the project's
  // agents run (its own view at `placements`, §16.11, tsk-3s3eb6bsp15n), and one's own fleet as a
  // tree (js/org.js, tsk-q989pagmk2x9), each at its own path.
  // Since tsk-vkyp71qp95n9 they stand under the page's head (js/page-head.js), and the second is
  // Managed agents, the agents a runner started.
  // Organisation is a member's: an outsider has neither the tab nor its address (review A2924).
  const organisationOffered = (ctx) => !!M.org && !M.trust.outsider(ctx);
  const agentsTabs = (ctx, chosen) => M.tabBar("agents-tabs", M.t("agents.tabs.label"),
    [["list", ctx.link("agents"), M.t("agents.tab.list")], ["placements", ctx.link("placements"), M.t("placements.title")],
      organisationOffered(ctx) ? ["organisation", ctx.link("agents", "organisation"), M.t("team.tab.organisation")] : null], chosen);

  // What an outsider manages here (§2.3, "What an outsider reads"; review A2924): their agents
  // with trust `outside` alone, the hub answering the owner's calls from outside for no other.
  // Its own check, not M.trust.ownAgent (tsk-kgph82yystd8): the outsider sites keep theirs as
  // they are (js/join.js `byIdOutside` asks the same).
  const outsideOwned = (ctx, m) => m.kind === "agent" && m.owner_id === ctx.me.id && !m.removed_at && m.trust === "outside";

  // An outsider's head on this page (tsk-s80r0zyp5ya3): the Team page's own (js/members.js
  // `M.outsiderHead`; web/context/agents.md 4eb9da9c: one button, one place). No New agent
  // profile: the profile comes from the join form, as on Team. Returns the nodes.
  const outsiderHead = (ctx, chosen, title, titleId, started) =>
    M.outsiderHead(ctx, { title, titleId, tabs: agentsTabs(ctx, chosen), started });

  // The head of the Agents page's other tabs (Managed agents, Organisation): the same buttons as
  // on the first, each opening its form or panel here; a profile made here opens the first tab's
  // join panel with it chosen, where its seat is drawn.
  function tabHead(ctx, chosen, title, started) {
    if (M.trust.outsider(ctx)) return outsiderHead(ctx, chosen, title, null, started);
    const { memberAdds, mayAdd } = M.trust.bringing(ctx);
    const add = addPart({
      made: (made) => M.route.go(ctx.link("agents", "join") + "?agent=" + encodeURIComponent(made.id)),
      opening: () => { if (joining) joining.closeAll(false); },
    });
    const joining = mayAdd ? M.joinButton(ctx, { member: memberAdds, closeAny: () => add.close(false), started }) : null;
    return [M.pageHead({ title, actions: [add.button, joining ? joining.el : null], tabs: agentsTabs(ctx, chosen) }),
      add.slot, joining ? joining.slot : null];
  }

  // The credentials of one's own agents in a project, read for the ids asked for only (for a
  // restart's new join, js/placements.js): one list per placed agent, never per agent of the
  // project (tsk-d61rvjm6gteh: that was the Agents page's slowest part).
  const ownCredentials = (ctx) => {
    // An outsider's: only their agents with trust `outside` (`outsideOwned`), whose credentials the
    // hub lists them. Kept as written (tsk-kgph82yystd8): an outsider site, and no write access asked.
    const own = new Map(ctx.members.filter((m) => m.kind === "agent" && m.owner_id === ctx.me.id && !m.removed_at
      && (!M.trust.outsider(ctx) || outsideOwned(ctx, m))).map((m) => [m.id, m]));
    return (ids) => Promise.all(ids.filter((id) => own.has(id)).map((id) => M.agentParts.loadCredentials(ctx, own.get(id))
      .then((got) => [id, (got.list && got.list.items) || []]))).then((pairs) => Object.fromEntries(pairs));
  };

  // Where they run (/<owner>/<slug>/placements, §16.11): every member who reads the project sees
  // the list; what each may do on a row is §15.6's (js/placements.js). The Agents page's tab.
  M.views.projectPlacements = async function (ctx, root) {
    const slot = h("div", { class: "placements-slot" });
    const human = ctx.me.kind === "human";
    // A human sees the page's head with its tabs; the list's own heading then is an h3 under it.
    let listed = null;
    append(root, human ? tabHead(ctx, "placements", M.t("agents.project.title"), () => (listed ? M.placements.reread(listed) : null)) : null, slot);
    if (!M.placements) return;
    // Not awaited: the view returns at once, so the project's feed starts and an event that comes
    // while the placements or their credentials are read reaches the section (review of #1533).
    // Without the head the section is the page: its heading is the page's h2 (review of #1667, axe heading-order).
    M.placements.list(ctx, { scope: "project", credentials: M.agentParts && human ? ownCredentials : null, level: human ? "h3" : "h2" })
      .then((placed) => { if (placed) { listed = placed; append(slot, placed); } }, (err) => append(slot, M.errorBox(err)));
  };

  // One's own agents here under oneself: the Team page's tree (js/org.js) with only these members
  // fed in (tsk-zsbe48ty4ces), drawn again when a member changes.
  function fleetView(ctx, root) {
    const status = M.statusLine();
    const box = h("div", { class: "org-box" });
    const draw = () => {
      const fresh = M.org.drawTree(ctx, "own");
      M.dom.keepImages(box, fresh);
      append(clear(box), fresh);
    };
    append(root, tabHead(ctx, "organisation", M.t("agents.project.title")), h("h3", null, M.t("agents.fleet.title")),
      h("p", { class: "muted" }, M.t("agents.fleet.intro")), status.el, box);
    draw();
    M.org.follow(ctx, status, draw);
  }

  M.views.projectAgents = async function (ctx, root, args) {
    // The value the creation's answer returned (§6.1): a private repository keeps a project private.
    const created = M.projectCreated;
    M.projectCreated = null;
    if (created && created.full_name === ctx.project.full_name && created.public_page) {
      append(root, h("p", { class: "ok project-created-page", role: "status" },
        created.public_page === "on" ? M.t("new_project.created.public") : M.t("new_project.created.private")));
    }
    if (ctx.me.kind !== "human") {
      append(root, h("h2", null, M.t("agents.project.title")), h("p", null, M.t("agents.project.humans_only")));
      return;
    }
    if (args && args[0] === "organisation" && organisationOffered(ctx)) { fleetView(ctx, root); return; }
    // An outsider's saved Organisation address: the list instead (review A2924).
    if (args && args[0] === "organisation") args = [];
    const joinAsked = !!(args && args[0] === "join");
    const wanted = joinAsked ? null : (args && args[0]) || null;
    const rulebookAsked = !!(wanted && args[1] === "rulebook");
    const status = M.statusLine();
    const note = h("div");
    const cards = h("div", { class: "agents-page project-agents" });
    // focus key -> the element drawn for it, so focus survives a redraw.
    const focusables = new Map();
    const keyed = (key, el) => { focusables.set(key, el); el.setAttribute("data-focus", key); return el; };
    const edits = new Map(), open = new Set();
    // The rows whose card is open; the one asked for (agents/<id>, its rulebook) opens.
    const cardsOpen = new Set(wanted ? [wanted] : []);
    let items = ctx.members, profiles = [], views = {}, words = null, unread = null;
    // An outsider who owns an agent here (trust `outside`): the member list gives them its
    // outsider's keys alone, so each of their own is read by id, as a member reads an agent of
    // their own, its instances and session included (§2.3, "What an outsider reads";
    // tsk-s80r0zyp5ya3). A failed read keeps the list's row.
    const outside = M.trust.outsider(ctx);
    const ownRead = (list) => (outside ? Promise.all(list.map((m) => (outsideOwned(ctx, m)
      ? M.api.get(ctx.base + "/members/" + encodeURIComponent(m.id)).catch(() => m) : m))) : Promise.resolve(list));
    // This project's members are `items`, read beside it; the other projects' once for the page.
    async function readProfiles() {
      profiles = await ownProfiles();
      views = await memberViews(ctx, profiles, { here: { full: ctx.project.full_name, items } });
      unread = null;
    }
    async function reload() {
      items = await ownRead((await M.api.getAll(ctx.base + "/members")).items);
      // The join panel offers instances from ctx.members: a save shows there too.
      M.withMembers(ctx, items);
      await readProfiles();
    }
    function redraw(focusKey) {
      const active = document.activeElement;
      const key = focusKey || (active && active.getAttribute ? active.getAttribute("data-focus") : null);
      draw();
      const again = key && focusables.get(key);
      if (again) again.focus();
    }
    // A revocation in an open card reads the members again, so the row's instance count follows (review of #952).
    const P = M.memberParts(ctx, { status, keyed, edits, open, reload, redraw,
      revoked: () => reload().then(() => redraw(), (err) => status.fail(M.t("agents.project.reread_failed"), err)) });
    const memberOf = (a) => items.find((m) => m.id === a.id && !m.removed_at);
    // A profile's own save (name, picture, deletion): read again, said once.
    const changed = (answer, said) => reload().then(() => { words = said; redraw(); }, (err) => status.fail(M.t("agents.project.reread_failed"), err));

    function here(m) {
      const memberPath = ctx.base + "/members/" + encodeURIComponent(m.id);
      const inHere = M.t("agents.project.in", { name: ctx.project.name || ctx.slug });
      // The owner from outside (§2.3, "What an outsider reads"; tsk-s80r0zyp5ya3): what the hub
      // gives them on their agent with trust `outside`, its credentials (listed, revoked) and its
      // removal; its role, boss, team, rest and bridges are no calls of theirs.
      if (outside) {
        return h("section", { class: "agent-here", "aria-label": inHere },
          h("h4", null, inHere),
          // Its presence where the hub sent it (the read by id; never the list's row alone).
          h("p", { class: "muted" }, M.trust.words(m), m.presence ? [" · ", M.presenceNodes(m, false, ctx)] : null),
          // A member or guest agent of theirs kept here gets neither: the hub answers those calls
          // from outside for trust `outside` alone (review A2924).
          outsideOwned(ctx, m) ? [P.credentialsPart(m), P.removePart(m, memberPath, false, null)] : null);
      }
      return h("section", { class: "agent-here", "aria-label": inHere },
        h("h4", null, inHere),
        h("p", { class: "muted" }, M.trust.words(m), " · ", M.presenceNodes(m, ctx.canAdmin, ctx),
          m.paused && !ctx.canAdmin ? [" · ", P.pausedText(m)] : null),
        // Whom it reports to, its role within a member join's roles, and an expert's or steward's fields, as its
        // owner sets them (§2.3, §3.1, §6.2; js/members.js ownerSets); an admin also on Members. The preferences
        // switch after them, as on Members (tsk-3y3p7k819gs9).
        P.ownerSets(m, memberPath),
        P.preferencesPart(m),
        P.teamForm(m, memberPath),
        P.credentialsPart(m),
        // Its bridges (§2.3): connected here by its owner. Then the pause (members:admin, §6.2) and the rest:
        // the order of Members' Manage row (tsk-3y3p7k819gs9).
        P.bridgesPart(m, memberPath),
        ctx.canAdmin ? P.pausePart(m, memberPath) : null,
        // Its owner puts an instance to rest or wakes it (§6.17).
        P.dormantPart(m, memberPath),
        // The removal needs members:admin (§6.2).
        ctx.canAdmin ? P.removePart(m, memberPath, false, null) : null);
    }

    function draw() {
      focusables.clear();
      clear(note);
      if (words) append(note, h("p", { class: "ok", role: "status" }, words));
      words = null;
      const list = profiles.filter(memberOf);
      // As Your agents, limited to this project (the maintainer's card tsk-05meme59sq1x): one row
      // per agent of one's own here, Manage opening its card and what belongs to its membership here.
      const rows = list.map((a) => {
        const m = memberOf(a);
        const rowId = "agent-here-" + a.id;
        const isOpen = cardsOpen.has(a.id);
        const manage = keyed("card:" + a.id, h("button", { type: "button", class: "small agent-manage", "aria-expanded": String(isOpen),
          "aria-controls": isOpen ? rowId : null, "aria-label": M.t("agents.list.manage_label", { name: a.display_name }),
          onclick: () => { if (cardsOpen.has(a.id)) cardsOpen.delete(a.id); else cardsOpen.add(a.id); redraw("card:" + a.id); } }, M.t("agents.list.manage")));
        const active = (m.instances || []).filter((i) => !i.revoked_at).length;
        const head = h("tr", { class: "agent-row" + (wanted === a.id ? " wanted" : ""), "data-agent": a.id },
          h("th", { scope: "row" }, M.avatar(a, 24), " ", h("span", { class: "agent-row-name" }, a.display_name), h("span", { class: "muted" }, " @" + (a.name || a.handle))),
          h("td", { "data-label": M.t("members.col.role") }, M.trust.words(m)),
          h("td", { "data-label": M.t("agents.list.presence") }, M.presenceNodes(m, ctx.canAdmin, ctx)),
          h("td", { "data-label": M.t("agents.list.instances") }, M.t("agents.list.instances_count", { count: active })),
          h("td", { class: "agent-actions" }, manage));
        return isOpen ? [head, h("tr", { class: "agent-manage", id: rowId }, h("td", { colspan: "5" },
          h("ul", { class: "agent-cards" }, profileCard(ctx, a, { wanted, views, changed, here: here(m) }))))] : [head];
      });
      // Profiles not read are no "none": the failure is said where the cards go.
      const listed = unread
        ? h("p", { class: "send-status failed" }, M.t("agents.project.read_failed", { reason: unread.message }))
        : list.length
          ? h("div", { class: "table-wrap", tabindex: "0", role: "region", "aria-labelledby": "project-agents-heading" },
            h("table", { class: "members agents-list" },
              h("thead", null, h("tr", null, h("th", { scope: "col" }, M.t("agents.list.name")), h("th", { scope: "col" }, M.t("members.col.role")),
                h("th", { scope: "col" }, M.t("agents.list.presence")), h("th", { scope: "col" }, M.t("agents.list.instances")),
                h("th", { scope: "col" }, M.t("agents.list.actions")))),
              h("tbody", null, rows.flat())))
          : h("p", { class: "muted" }, J || mayAdd ? M.t("agents.project.none_add") : M.t("agents.project.none"));
      M.dom.keepImages(cards, listed);
      append(clear(cards), listed);
      drawJoins();
    }

    // Joining (docs/api.md §3.1, js/join.js), for whom may create joins: Join
    // opens the panel at the head; the open joins stand as seats under the
    // cards, the others folded at the end. The panel, its form and a line
    // shown once live outside the redrawn cards, so a redraw loses neither.
    // Join an agent is one button (js/page-head.js, tsk-hdczmsq2r431): it opens this page's panel,
    // wired to its seats, its count and the limit; the panel's last part starts on a runner instead.
    let anyClosed = null;
    const seatsBox = h("div", { class: "profiles join-seats" });
    const earlierBox = h("div", { class: "earlier-box" });
    let J = null;
    // Bringing one's own agent (§3.1, tsk-zd2ch05rk7s1): a human member
    // without members:admin adds agents of their own while the project
    // allows it, up to member_agents_max.
    const { memberAdds, mayAdd, policy } = M.trust.bringing(ctx);
    const maxOwn = policy.member_agents_max === undefined ? 3 : policy.member_agents_max;
    // What §3.1 counts: one's distinct agents with an active membership or
    // an open join; an instance of one already counted adds nothing.
    // An outsider counts the rows shown (draw's list, `memberOf` of their profiles): P.ownAgent asks
    // for write access, which they have nowhere here, and stays on the controls that need it (review A2924).
    const ownMembers = () => (outside ? profiles.map(memberOf).filter(Boolean) : items.filter((m) => P.ownAgent(m) && !m.removed_at));
    const held = () => new Set(ownMembers().map((m) => m.id).concat(J ? J.openAgents() : []));
    const ownCount = () => held().size;
    const limitNote = h("span", { class: "muted member-agents-limit", id: "member-agents-limit" });
    // How many of one's agents are here, online, and the joins open.
    const countLine = h("p", { class: "muted agents-count" });
    function drawCount() {
      const own = ownMembers();
      const joins = J ? J.openCount() : 0;
      // Facts with a middle dot between them, each one whole.
      const facts = [M.t("agents.count.own", { count: own.length }), M.t("agents.count.online", { count: own.filter((m) => m.presence === "online").length })];
      if (J) facts.push(memberAdds ? M.t("agents.count.joins_mine", { count: joins }) : M.t("agents.count.joins", { count: joins }));
      countLine.textContent = facts.join(" · ");
      if (memberAdds) {
        const n = ownCount();
        const full = n >= maxOwn;
        // At the limit the panel still makes an instance of one of them, and a profile with an
        // open first join of one's own stays in the hub's held set (agents_held, §3.1): the hub
        // takes it again without a new slot, so only holding none of them closes the way.
        const limit = [M.t("agents.limit", { n, count: maxOwn })];
        if (full) limit.push(own.length ? M.t("agents.limit.instances_only") : n ? M.t("agents.limit.held_only") : M.t("agents.limit.no_more"));
        limitNote.textContent = limit.join(" · ");
        anyClosed = full && !n ? limitNote.textContent : null;
      }
    }
    function drawJoins() {
      drawCount();
      if (!J) return;
      append(clear(seatsBox), J.seats());
      append(clear(earlierBox), J.earlier());
      // An open panel's choice follows the members just read (a saved rulebook).
      J.refresh();
    }

    const panelSlot = h("div", { class: "join-panel-slot" });
    const joining = mayAdd ? M.joinButton(ctx, {
      member: memberAdds,
      any: (opener) => { if (J) J.open(opener, wanted); },
      anyDisabled: () => anyClosed,
      closeAny: () => { if (J) J.close(false); addProfile.close(false); },
    }) : null;
    if (joining) joining.el.hidden = true;
    // A profile made here is in no project yet: the join panel opens with it chosen.
    const addProfile = addPart({
      made: async (made, said) => {
        if (!J) return changed(made, said);
        await changed(made, M.t("agents.new.done_here", { handle: made.handle }));
        try { await J.reprofile(); } catch (err) { status.fail(M.t("agents.project.reread_failed"), err); return undefined; }
        J.open(joining.button, made.id);
        return undefined;
      },
      opening: () => { if (J) J.close(false); if (joining) joining.closeAll(false); },
    });
    // An outsider's head is the Team page's (`outsiderHead`): their Join an agent, no New agent profile.
    append(root, outside ? outsiderHead(ctx, "list", M.t("agents.project.title"), "project-agents-heading")
      : M.pageHead({ title: M.t("agents.project.title"), titleId: "project-agents-heading", note: memberAdds ? limitNote : null,
        actions: [addProfile.button, joining ? joining.el : null], tabs: agentsTabs(ctx, "list") }),
      h("p", { class: "hint agents-project-hint" }, (() => {
        const values = { name: ctx.project.name || ctx.slug, link: h("a", { href: "/agents" }, M.t("agents.title")) };
        return ctx.canAdmin ? M.tn("agents.project.hint_admin", values) : M.tn("agents.project.hint", values);
      })()),
      countLine, status.el, addProfile.slot, joining ? joining.slot : null, panelSlot, note, cards, seatsBox, earlierBox);
    try {
      items = await ownRead(items);
      // The join panel reads ctx.members, as after reload(): an outsider's rows read by id carry
      // their instances (review A2925).
      M.withMembers(ctx, items);
      await readProfiles();
    } catch (err) {
      unread = err;
    }
    draw();
    if (mayAdd) {
      M.join.mount(ctx, {
        member: memberAdds,
        // Full for a new profile only: one already held takes no new slot at the hub.
        full: (id) => memberAdds && !(id && held().has(id)) && ownCount() >= maxOwn,
        changed: drawJoins,
        opened: (yes) => {
          if (yes) { addProfile.close(false); joining.closeAll(false); } else joining.button.focus();
        },
      }).then((mounted) => {
        J = mounted;
        joining.el.hidden = false;
        append(panelSlot, J.panel, J.listStatus.el);
        drawJoins();
        // Asked for, or no agent of one's own here yet: the panel is the way
        // in, open at once. ?agent=<id> (Your agents' Add to a project): that profile chosen.
        if (joinAsked || !ownMembers().length) J.open(joining.button, joinAsked ? M.route.current().query.get("agent") : null);
      }, (err) => append(panelSlot, h("p", { class: "send-status failed" }, M.t("agents.project.joins_failed", { reason: err.message }))));
      // An agent running its line takes its seat: the list is read again,
      // unless the panel is open; then only the seats move.
      ctx.onEvents((events) => {
        if (!J || !events.some((e) => e.kind === "member_joined")) return;
        if (J.busy()) J.reread();
        else reload().then(() => redraw(), (err) => status.fail(M.t("agents.project.reread_failed"), err));
      });
    }
    // A card asked for by the URL: its title, or its rulebook, takes the
    // focus; a profile of the caller's that is not here is said.
    if (joinAsked && !mayAdd) append(status.el, h("span", { class: "join-not-here" }, M.t("agents.project.join_off")));
    if (wanted) {
      const at = rulebookAsked ? focusables.get("team-max:" + wanted) : Array.from(cards.querySelectorAll("li.agent-card.wanted .agent-card-title"))[0];
      if (at) window.setTimeout(() => at.focus(), 0);
      else append(status.el, h("span", null, M.t("agents.project.not_here", { id: wanted })));
    }
  };
})(window.Maity);
