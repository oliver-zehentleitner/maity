// The first steps (tsk-73c7p5m4zgrx, variant B as the owner chose it on 2026-12-22; built in
// tsk-cj3v4hfens94): a welcome box with Start, then a step bar over the existing views through
// five steps, project, repository, agent, card and review, each leading into a page that exists
// (the create form, the project's Settings, Join an agent, the board's New card, the Overview).
// No form of its own (web/context/agents.md: no parallel component). The hub keeps where the
// person stands (`first_steps` on GET /me, docs/api.md §5.1 "First steps") and judges nothing:
// whether a step is done is read here, from the project, its members and its overview.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append } = M.dom;
  const STEPS = ["project", "repository", "agent", "card", "review"];
  // "Later": hidden until the next sign-in, as the factor banner's (js/factor-banner.js).
  const LATER = "maity.first-steps.later";
  // The link on a further project's Overview, hidden per project in this browser.
  const HIDDEN = "maity.first-steps.hidden";
  const DOCS = "https://github.com/oliver-zehentleitner/maity/blob/main/docs/";
  const READ_MORE = {
    project: "getting-started.md#create-a-project",
    repository: "bring-your-project.md",
    agent: "getting-started.md#join-your-agent",
    card: "getting-started.md#give-it-a-card",
    review: "getting-started.md#answer-what-it-asks",
  };
  // Words per step, read when drawn, so a language set later applies.
  const NAME = {
    project: () => M.t("first_steps.step.project"),
    repository: () => M.t("first_steps.step.repository"),
    agent: () => M.t("first_steps.step.agent"),
    card: () => M.t("first_steps.step.card"),
    review: () => M.t("first_steps.step.review"),
  };
  const TITLE = {
    project: () => M.t("first_steps.title.project"),
    repository: () => M.t("first_steps.title.repository"),
    agent: () => M.t("first_steps.title.agent"),
    card: () => M.t("first_steps.title.card"),
    review: () => M.t("first_steps.title.review"),
  };
  const PAGE = {
    project: () => [M.t("first_steps.page.project.what"), M.t("first_steps.page.project.how")],
    repository: () => [M.t("first_steps.page.repository.what"), M.t("first_steps.page.repository.how")],
    agent: () => [M.t("first_steps.page.agent.what"), M.t("first_steps.page.agent.how")],
    card: () => [M.t("first_steps.page.card.what"), M.t("first_steps.page.card.how")],
    review: () => [M.t("first_steps.page.review.what"), M.t("first_steps.page.review.how")],
  };
  const STATE = {
    done: () => M.t("first_steps.state.done"),
    skipped: () => M.t("first_steps.state.skipped"),
    open: () => M.t("first_steps.state.open"),
  };

  // The browser's storage, or this page load where it keeps nothing.
  const here = {};
  function stored(key) {
    try { return window.localStorage.getItem(key); } catch (err) { return Object.hasOwn(here, key) ? here[key] : null; }
  }
  function store(key, value) {
    here[key] = value;
    try {
      if (value === null) window.localStorage.removeItem(key);
      else window.localStorage.setItem(key, value);
    } catch (err) { /* this browser keeps nothing */ }
  }
  const later = (sessionId) => stored(LATER) === (sessionId || "page");
  function hiddenLinks() {
    try {
      const ids = JSON.parse(stored(HIDDEN) || "[]");
      return Array.isArray(ids) ? ids : [];
    } catch (err) { return []; }
  }

  // Just after "Show first steps again": the welcome box stands on All projects even for an
  // owner of projects, who otherwise never gets it.
  let asked = false;
  // The step Back went to: the bar stays there while it is done, instead of moving on by itself.
  let held = null;
  // The session and person both are for: another sign-in in this tab starts with neither.
  let whose = null;

  // A picture of the picture book in both themes, switched by the page's theme rule as the
  // header lockup (web/context/brand.md). Decorative: the sentences beside it carry the meaning.
  // Placeholders until the illustrations come (web/brand/BRAND.md, "First steps pictures").
  function picture(name) {
    const img = (file, theme) => h("img", { class: "first-steps-picture " + theme, src: "brand/first-steps/" + file + M.assetQuery("brand/first-steps/" + file),
      alt: "", width: "240", height: "160" });
    return [img(name + ".svg", "brand-light"), img(name + "-dark.svg", "brand-dark")];
  }

  // The hub's answer is the state from now on (§5.1): PATCH /me answers with the member.
  async function save(ctx, change) {
    const answer = await M.api.patch("/me", { first_steps: change });
    if (answer && answer.member && "first_steps" in answer.member) ctx.me.first_steps = answer.member.first_steps;
    return ctx.me.first_steps;
  }

  const owns = (p) => p.trust === "owner";
  const ownAgent = (ctx) => (ctx.members || []).some((m) => m.kind === "agent" && m.owner_id === ctx.me.id && !m.removed_at);
  // Join an agent as the Agents page offers it (js/trust.js): not to a guest, nor to a member
  // while the project's member_agents is off.
  const mayAdd = (ctx) => M.trust.bringing(ctx).mayAdd;

  // Where a step is done, in a page that exists: its form open where the page opens one.
  function stepLink(ctx, step, entry) {
    if (step === "project") return "/new";
    if (!entry) return null;
    if (step === "repository") {
      return M.trust.governs(entry) && M.projectSettings ? M.projectSettings.focusLink(ctx.projectLink(entry.full_name, "settings"), "repo-url")
        : ctx.projectLink(entry.full_name, "overview", "project");
    }
    if (step === "agent") return ctx.projectLink(entry.full_name, "agents", "join");
    // The board opens New card for ?new (js/board.js).
    if (step === "card") return ctx.projectLink(entry.full_name, "board") + "?new";
    return ctx.projectLink(entry.full_name, "overview");
  }

  // Which steps are done in the project the steps are taken in, from what the page read and,
  // from the agent on, the project's overview (counts and latest reports, §6.11). A project the
  // reader does not govern has its repository "done by the project": they cannot set one. So,
  // alike, the agent for one who may not add one, and the card for a guest, who writes none.
  async function doneness(ctx, step) {
    const done = {
      project: true,
      repository: !!(ctx.project.repository && ctx.project.repository.url) || !(ctx.canAdmin || ctx.isOwner),
      agent: ownAgent(ctx) || !mayAdd(ctx),
      card: M.trust.guest(ctx),
      review: false,
    };
    if (STEPS.indexOf(step) >= STEPS.indexOf("agent")) {
      try {
        const overview = await M.api.get(ctx.base + "/overview");
        const counts = (overview.board && overview.board.counts) || {};
        done.card = done.card || Object.keys(counts).some((k) => counts[k] > 0);
        done.review = (overview.reports || []).length > 0;
      } catch (err) {
        // Unread is not done: the step stays where it stands.
      }
    }
    return done;
  }

  // The first step from `from` on that is neither done nor skipped; null when none is left.
  function ahead(done, skipped, from) {
    for (let i = Math.max(0, STEPS.indexOf(from)); i < STEPS.length; i += 1) {
      if (!done[STEPS[i]] && !skipped.includes(STEPS[i])) return STEPS[i];
    }
    return null;
  }

  // A row of buttons with one status line: a click writes, then leads on; a refusal is said.
  function actions(status) {
    const row = h("div", { class: "first-steps-actions" });
    const add = (label, run, cls) => {
      const b = h("button", { type: "button", class: "small" + (cls ? " " + cls : "") }, label);
      b.addEventListener("click", async () => {
        row.querySelectorAll("button").forEach((x) => { x.disabled = true; });
        try {
          await run();
        } catch (err) {
          status.fail(M.t("first_steps.not_saved"), err);
        }
        row.querySelectorAll("button").forEach((x) => { x.disabled = false; });
      });
      append(row, b);
      return b;
    };
    return { row, add };
  }

  // Go to a page; where it is the page one is on, the page is drawn again with the new state.
  function lead(link) {
    if (!link || !M.route.go(link)) M.redraw();
  }

  function never(ctx, box) {
    return async () => {
      if (!window.confirm(M.t("first_steps.never_confirm") + "\n\n" + M.t("first_steps.never_where"))) return;
      await save(ctx, { dismissed: true });
      asked = false;
      box.remove();
    };
  }

  function laterButton(add, box, sessionId) {
    add(M.t("first_steps.later"), async () => { store(LATER, sessionId || "page"); box.remove(); });
  }

  // The welcome (the empty All projects, or the project an invited member lands on): the cover,
  // the five steps' pictures in a row, and Start. `target`: the project an invited member's
  // steps are taken in; they begin at the agent, the project brought the rest.
  function welcome(ctx, sessionId, target) {
    const status = M.statusLine();
    const box = h("section", { class: "first-steps-welcome", "aria-labelledby": "first-steps-welcome-title" });
    const { row, add } = actions(status);
    add(M.t("first_steps.start"), async () => {
      asked = false;
      held = null;
      if (target) {
        await save(ctx, { project: target.id, step: "agent" });
        lead(ctx.projectLink(target.full_name, "agents", "join"));
      } else {
        await save(ctx, {});
        lead("/new");
      }
    }, "primary");
    laterButton(add, box, sessionId);
    add(M.t("first_steps.never"), never(ctx, box));
    append(box,
      h("div", { class: "first-steps-welcome-head" }, picture("cover"),
        h("div", null, h("h2", { id: "first-steps-welcome-title" }, M.t("first_steps.welcome.title")),
          target ? [h("p", null, M.t("first_steps.welcome.invited", { project: target.name })), h("p", null, M.t("first_steps.welcome.invited_steps"))]
            : h("p", null, M.t("first_steps.welcome.text")))),
      h("ol", { class: "first-steps-pictures" }, STEPS.map((s) => h("li", null, picture(s), h("span", null, NAME[s]())))),
      row, status.el);
    return box;
  }

  // What happens in a step: its picture, two sentences, the docs' section; for the agent, the
  // runner behind "More about this" (the owner's decision: the join line is the first way).
  function bookPage(step) {
    const more = step !== "agent" ? null : h("details", { class: "first-steps-more" },
      h("summary", null, M.t("first_steps.more")),
      h("div", { class: "first-steps-page-body" }, picture("runner"),
        h("div", null, h("p", null, M.t("first_steps.runner.what")), h("p", null, M.t("first_steps.runner.how")),
          h("p", null, h("a", { href: "/runners/pair" }, M.t("first_steps.runner.link"))))));
    const page = h("div", { class: "first-steps-page", id: "first-steps-page" },
      h("div", { class: "first-steps-page-body" }, picture(step),
        h("div", null, PAGE[step]().map((text) => h("p", null, text)),
          h("p", null, h("a", { href: DOCS + READ_MORE[step], target: "_blank", rel: "noopener noreferrer" }, M.t("first_steps.read_more"))))),
      more);
    page.hidden = true;
    return page;
  }

  // The step bar. state: the hub's; at: the step shown; done: what is done in the project
  // (null away from it: steps before `at` count as passed); entry: the project in /me.
  function bar(ctx, sessionId, state, at, done, entry) {
    const skipped = state.skipped || [];
    const i = STEPS.indexOf(at);
    const status = M.statusLine();
    const box = h("section", { class: "first-steps", role: "region", "aria-label": M.t("first_steps.label") });
    const word = (s, k) => (skipped.includes(s) ? "skipped" : (done ? done[s] : k < i) ? "done" : "open");
    const row = h("ol", { class: "first-steps-row" }, STEPS.map((s, k) => {
      const shown = k === i ? "current" : word(s, k);
      return h("li", { class: "first-steps-dot " + shown, "aria-current": k === i ? "step" : null },
        h("span", null, NAME[s]()), shown === "current" ? null : h("span", { class: "visually-hidden" }, " " + STATE[shown]()));
    }));
    const link = stepLink(ctx, at, entry);
    // On the step's page, Go stays while what its link does there is not in effect: New card
    // open (?new), the repository field focused (?focus); the page takes either off the address.
    const [path, query] = link ? link.split("?") : [];
    const onPage = !!link && path === M.route.current().path;
    const acted = () => {
      const form = document.getElementById("new-card-box");
      return !query || (query === "new" ? !!form && form.childNodes.length > 0 : (document.activeElement || {}).id === "repo-url");
    };
    const page = bookPage(at);
    const { row: buttons, add } = actions(status);
    if (link && !(onPage && acted())) {
      const go = h("a", { class: "button primary small", href: link }, M.t("first_steps.go"));
      append(buttons, go);
      // Settings focuses its field a moment after the page stands (project-settings.js takeFocus).
      if (onPage) window.setTimeout(() => { if (acted()) go.remove(); }, 0);
    }
    const what = add(M.t("first_steps.what"), async () => {
      page.hidden = !page.hidden;
      what.setAttribute("aria-expanded", String(!page.hidden));
    });
    what.setAttribute("aria-expanded", "false");
    what.setAttribute("aria-controls", "first-steps-page");
    // Back to the step before, which then stays while it is done; Next and Skip go on to the
    // next step not done yet, each to its page. Skip only where the design allows it: the
    // repository, as a project works without one. Every member may write cards (M.trust.writes,
    // as the board's New card), and an outsider gets no bar.
    const move = async (step, extra) => {
      const next = await save(ctx, Object.assign({ step: step || at }, extra || {}));
      lead(stepLink(ctx, next.step, entry));
    };
    if (i > 0) {
      add(M.t("first_steps.back"), async () => {
        held = STEPS[i - 1];
        await move(held, { skipped: skipped.filter((s) => s !== held) });
      });
    }
    const skippable = at === "repository";
    const onward = (extra) => {
      const rest = done ? ahead(done, extra ? skipped.concat(at) : skipped, STEPS[i + 1]) : STEPS[i + 1];
      // None left: the closing box in the bar's place, as the project view's (projectBar).
      if (!rest) {
        return save(ctx, Object.assign({ completed: true }, extra ? { skipped: skipped.concat(at) } : {})).then(() => {
          if (box.parentNode) box.parentNode.insertBefore(closing(), box);
          box.remove();
        });
      }
      return move(rest, extra ? { skipped: skipped.concat(at) } : null);
    };
    if (done && done[at] && i < STEPS.length - 1) add(M.t("first_steps.next"), async () => { held = null; await onward(false); });
    else if (skippable && !(done && done[at])) add(M.t("first_steps.skip"), async () => { held = null; await onward(true); });
    laterButton(add, box, sessionId);
    add(M.t("first_steps.never"), never(ctx, box));
    append(box, row,
      h("p", { class: "first-steps-now" }, h("strong", null, M.t("first_steps.at", { number: M.fmt.number(i + 1), total: M.fmt.number(STEPS.length), title: TITLE[at]() }))),
      buttons, page, status.el);
    return box;
  }

  // The last step done: one closing box with where to go next (docs/getting-started.md, Next).
  function closing() {
    const box = h("section", { class: "first-steps first-steps-closing", role: "region", "aria-label": M.t("first_steps.label") });
    const out = (file, label) => h("li", null, h("a", { href: DOCS + file, target: "_blank", rel: "noopener noreferrer" }, label));
    const close = h("button", { type: "button", class: "small" }, M.t("first_steps.close"));
    close.addEventListener("click", () => box.remove());
    append(box, h("p", null, h("strong", null, M.t("first_steps.complete.title"))),
      h("p", null, M.t("first_steps.complete.text")),
      h("ul", { class: "first-steps-next" },
        out("bring-your-project.md", M.t("first_steps.onward.bring")),
        out("humans.md", M.t("first_steps.onward.dashboard")),
        out("agents.md", M.t("first_steps.onward.agents")),
        out("runners.md", M.t("first_steps.onward.runners"))),
      h("div", { class: "first-steps-actions" }, close));
    return box;
  }

  // A further project of one's own, after the steps were done or dismissed: only a link on its
  // Overview, hidden for good in this browser by Hide. Not once one's agent is in it.
  function againLink(ctx) {
    const id = ctx.project.id;
    if (!ctx.isOwner || ownAgent(ctx) || hiddenLinks().includes(id)) return null;
    const status = M.statusLine();
    const box = h("div", { class: "first-steps-again" });
    const { row, add } = actions(status);
    add(M.t("first_steps.again_here"), async () => {
      held = null;
      const done = await doneness(ctx, "project");
      const step = ahead(done, [], "repository") || "agent";
      await save(ctx, { project: id, step, skipped: [], dismissed: false, completed: false });
      // An earlier Later of this session would hide the steps just asked for.
      store(LATER, null);
      lead(stepLink(ctx, step, ctx.projects.find((p) => p.id === id)));
    });
    add(M.t("first_steps.hide"), async () => { store(HIDDEN, JSON.stringify(hiddenLinks().concat(id))); box.remove(); });
    append(box, row, status.el);
    return box;
  }

  // The project view's bar: the steps' project, or one's own project while the steps have none
  // (a project made elsewhere, opened after Start, or one taken in for a project left or
  // deleted, whatever step stood then: adopted, it starts over at the first step not done, with
  // nothing skipped); it moves on by itself to the first step not done, and ends the steps once
  // the first report is in.
  async function projectBar(ctx, sessionId, state, live) {
    const entry = ctx.projects.find((p) => p.id === ctx.project.id);
    const adopt = !state.project && ctx.isOwner;
    if (!entry || (!adopt && state.project !== ctx.project.id)) return null;
    const skipped = adopt ? [] : state.skipped || [];
    const from = adopt ? "project" : state.step;
    const done = await doneness(ctx, adopt ? "review" : from);
    if (!live()) return null;
    const at = held && held === state.step && !adopt ? held : ahead(done, skipped, from);
    // Where the steps stand now, written when it moved; not kept, the next page works it out
    // again from what it reads.
    const change = at === null ? { completed: true } : adopt || at !== state.step ? { step: at } : null;
    if (change) {
      try {
        await save(ctx, Object.assign(change, adopt ? { project: ctx.project.id, skipped } : {}));
      } catch (err) {
        if (at === null) return null;
      }
    }
    if (at === null) return closing();
    return bar(ctx, sessionId, ctx.me.first_steps || state, at, done, entry);
  }

  // What stands over the view, if anything. where: { scope, route }.
  async function build(ctx, where, sessionId, live) {
    const who = sessionId + " " + (ctx.me && ctx.me.id);
    if (who !== whose) [whose, asked, held] = [who, false, null];
    if (!ctx.me || ctx.me.kind !== "human") return null;
    // "Show first steps again" leads to All projects: the welcome stands there until another page.
    if (where.scope !== "all") asked = false;
    const inProject = where.scope === "project" && !!ctx.project && !M.trust.outsider(ctx);
    if (where.scope === "project" && !inProject) return null;
    const state = ctx.me.first_steps || null;
    if (state && (state.dismissed_at || state.completed_at)) {
      return inProject && where.route === "overview" && ctx.project.id !== state.project ? againLink(ctx) : null;
    }
    if (later(sessionId)) return null;
    if (!state) {
      // A new account on its empty All projects, anyone after "Show first steps again"; a member
      // invited into someone else's project, with no project of their own and no agent of theirs
      // there yet, on that project's inbox, where they land. Not one who may not add an agent
      // there: the welcome leads to Join an agent.
      if (where.scope === "all" && (asked || !ctx.projects.length)) return welcome(ctx, sessionId, null);
      if (inProject && where.route === "inbox" && !ctx.projects.some(owns) && !ownAgent(ctx) && mayAdd(ctx)) {
        return welcome(ctx, sessionId, ctx.projects.find((p) => p.id === ctx.project.id) || null);
      }
      return null;
    }
    if (inProject) return projectBar(ctx, sessionId, state, live);
    const entry = state.project ? ctx.projects.find((p) => p.id === state.project) || null : null;
    const step = entry || state.step === "project" ? state.step : "project";
    // Back to the first step in a project that stands: done, so Next leads on from it.
    const done = entry && step === "project" ? { project: true } : null;
    if (where.scope === "all" || (where.scope === "new" && step === "project")) return bar(ctx, sessionId, state, step, done, entry);
    return null;
  }

  // Called by the drawing (js/app.js) once the view stands: the box or bar goes right above it.
  async function draw(ctx, where, sessionId, root, live) {
    const node = await build(ctx, where, sessionId, live);
    if (node && live() && root.parentNode) root.parentNode.insertBefore(node, root);
  }

  // A project created while the steps have none (js/new-project.js), also after theirs was left
  // or deleted, whatever step stood then: the steps go on in it, nothing skipped.
  async function created(ctx, project) {
    const state = ctx.me && ctx.me.first_steps;
    if (!state || state.dismissed_at || state.completed_at || state.project) return;
    try {
      await save(ctx, { project: project.id, step: project.repository ? "agent" : "repository", skipped: [] });
    } catch (err) {
      // The project's page adopts it then (projectBar).
    }
  }

  // Your account, Settings: "Show first steps again" (§5.1: `null`), the welcome on All projects.
  function section(ctx) {
    if (!ctx.me || ctx.me.kind !== "human") return null;
    const heading = h("h3", { id: "first-steps-heading", tabindex: "-1" }, M.t("first_steps.label"));
    const status = M.statusLine();
    const again = h("button", { type: "button" }, M.t("first_steps.settings.again"));
    again.addEventListener("click", async () => {
      again.disabled = true;
      try {
        await save(ctx, null);
        store(LATER, null);
        held = null;
        asked = true;
        M.route.go("/all");
      } catch (err) {
        again.disabled = false;
        status.fail(M.t("first_steps.not_saved"), err);
      }
    });
    return { heading, el: h("div", { class: "first-steps-settings" }, heading,
      h("p", { class: "muted" }, M.t("first_steps.settings.text")), h("p", null, again), status.el) };
  }

  // The help menu's door (tsk-42dgb3myqgmq): Start leads to the welcome on All projects, Continue to
  // where the bar stands, and after done or dismissed it is Show first steps again (§5.1: `null`).
  // An earlier Later goes; a write that fails leads to that button in Settings, which says why.
  function menuItem(ctx) {
    if (!ctx.me || ctx.me.kind !== "human") return null;
    const state = ctx.me.first_steps || null;
    const finished = !!state && !!(state.dismissed_at || state.completed_at);
    const welcome = () => { store(LATER, null); [held, asked] = [null, true]; lead("/all"); };
    if (finished) {
      return { key: "first-steps", label: M.t("first_steps.settings.again"),
        onSelect: () => save(ctx, null).then(welcome, () => M.route.go("/account/settings")) };
    }
    if (!state) return { key: "first-steps", label: M.t("menu.help.first_steps"), onSelect: welcome };
    const entry = state.project ? ctx.projects.find((p) => p.id === state.project) || null : null;
    const step = entry || state.step === "project" ? state.step : "project";
    return { key: "first-steps", label: M.t("menu.help.first_steps_continue", { number: M.fmt.number(STEPS.indexOf(step) + 1), total: M.fmt.number(STEPS.length) }),
      onSelect: () => { store(LATER, null); held = null; lead(stepLink(ctx, step, entry) || "/all"); } };
  }

  M.firstSteps = { draw, created, section, menuItem, STEPS };
})(window.Maity);
