// Managing cards on the board (docs/api.md §6.4): a new card, moving a card
// between the columns a human may move it to (a status menu, and dragging
// for a pointer), and assigning it. Which moves are offered mirrors the
// hub's rules (hub cards.check_transition); the hub still decides, and its
// refusal is said in words. Within a column, tasks:admin places a card
// above or below another (POST …/move); the order is the hub's rank.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear } = M.dom;

  const CLOSED = new Set(["done", "cancelled"]);
  // Scopes by role (docs/api.md §2.3).
  // A card's labels and kinds, read from the catalog when drawn.
  const LABELS = [["", () => M.t("cards.label.none")], ["feature", () => M.t("cards.label.feature")], ["fix", () => M.t("cards.label.fix")], ["chore", () => M.t("cards.label.chore")]];
  const KINDS = [["task", () => M.t("cards.kind.task")], ["maintenance_round", () => M.t("cards.kind.maintenance_round")]];

  // The hub's refusals, in words; anything else is shown as it comes.
  const REFUSALS = {
    invalid_transition: () => M.t("cards.refused.invalid_transition"),
    dependencies_open: () => M.t("cards.refused.dependencies_open"),
    not_holder: () => M.t("cards.refused.not_holder"),
    lease_active: () => M.t("cards.refused.lease_active"),
    release_not_ready: () => M.t("cards.refused.release_not_ready"),
    release_card: () => M.t("cards.refused.release_card"),
    project_closed: () => M.t("cards.refused.project_closed"),
    not_a_member: () => M.t("cards.refused.not_a_member"),
    cycle: () => M.t("cards.refused.cycle"),
    unknown: () => M.t("cards.refused.unknown"),
    missing: () => M.t("cards.refused.missing"),
  };
  const refusal = (code) => (Object.hasOwn(REFUSALS, code) ? REFUSALS[code]() : null);
  // The refusals of handing a card to an outsider's agent (docs/api.md §6.5 "Only a human, or a
  // confirmation, puts an outsider to work"; "An outsider's claim"), in words: a card not open to
  // it (a takeover that would leave it holding the card included), a call from an agent, a human
  // without tasks:admin; and a caller with trust outside naming open_to_outsiders (§6.4).
  const FORBIDDEN = {
    not_open_to_outsiders: () => M.t("cards.refused.not_open_to_outsiders"),
    humans_only: () => M.t("cards.refused.humans_only"),
    outside_trust: () => M.t("cards.refused.outside_trust"),
    // §6.5 "Who confirms", "The re-check": a confirmation or decline by someone who confirms
    // nothing now (the requesting agent's owner included), and a card under an objection hold.
    not_a_confirmer: () => M.t("cards.refused.not_a_confirmer"),
    objection_open: () => M.t("cards.refused.objection_open"),
    // §6.5 "An outsider's claim": a confirmer declined this agent's request on the card since it
    // was last reopened or reassigned.
    declined_on_card: () => M.t("cards.refused.declined_on_card"),
  };
  function forbidden(err) {
    const d = (err.code === "forbidden" && err.details) || null;
    if (!d) return null;
    if (Object.hasOwn(FORBIDDEN, d.reason || "")) return FORBIDDEN[d.reason]();
    return !d.reason && d.scope === "tasks:admin" ? M.t("cards.refused.tasks_admin") : null;
  }

  function said(err) {
    if (forbidden(err)) return { message: forbidden(err) };
    // §6.5: an outsider's agent with as many claim requests waiting as the project's
    // `outside_claim_requests_open_max` allows.
    const cap = err.code === "forbidden" && err.details && err.details.reason === "outside_claim_requests_open_max";
    // The sentence names the number; without a whole `max` the hub's own words stand instead.
    if (cap && Number.isInteger(err.details.max)) {
      return { message: M.t("cards.refused.outside_claim_requests_open_max", { max: err.details.max }) };
    }
    if (cap && err.message) return { message: err.message };
    // §6.4 `policy.head_approvals`: said from the refusal's details, in every language. A caller from
    // outside gets `needed` alone; without a whole `needed` of 1 or more, or with an empty head, the
    // hub's own words stand.
    const head = err.code === "forbidden" && err.details && err.details.reason === "head_approvals" ? err.details : null;
    if (head && Number.isInteger(head.needed) && head.needed >= 1 && head.merged_head !== "" && head.approved_head !== "") {
      const short = (sha) => sha.slice(0, 7);
      if (typeof head.merged_head !== "string" || !Number.isInteger(head.counted)) {
        return { message: M.t("cards.refused.head_approvals.outside", { count: head.needed }) };
      }
      const o = { merged: short(head.merged_head), counted: head.counted, count: head.needed };
      return { message: typeof head.approved_head === "string"
        ? M.t("cards.refused.head_approvals", { merged: o.merged, approved: short(head.approved_head), counted: o.counted, count: o.count })
        : M.t("cards.refused.head_approvals.none", { merged: o.merged, counted: o.counted, count: o.count }) };
    }
    // A parent waits for its subtasks (§6.4): the open ones by id.
    const kids = err.code === "dependencies_open" && err.details && err.details.children;
    if (kids && kids.length) {
      const deps = (err.details.open || []).filter((id) => !kids.includes(id));
      const o = { count: kids.length, subtasks: M.fmt.list(kids), deps: M.fmt.list(deps) };
      return { message: deps.length ? M.t("cards.refused.subtasks_and_deps", o) : M.t("cards.refused.subtasks", o) };
    }
    if (refusal(err.code)) return { message: refusal(err.code) };
    const fields = M.dom.invalidFields(err);
    if (fields) {
      const words = Object.entries(fields).map(([f, r]) => f.replace("_", " ") + ": " + (refusal(r) || r));
      return { message: words.join("; ") };
    }
    return err;
  }

  // §6.4 "The override": a human with project:admin closes a card past the approved-head refusal
  // with a written reason. Offered after that refusal alone: the page does not work out the gate.
  const overridable = (ctx, err) => !!(err && err.code === "forbidden" && err.details && err.details.reason === "head_approvals"
    && ctx.me && ctx.me.kind === "human" && ctx.canAdmin);
  // The hub's bound, in characters as it counts them (code points); it refuses, never trims.
  const OVERRIDE_MAX = 16384;
  const OVERRIDE_REFUSALS = {
    required: () => M.t("cards.override.error.required"),
    too_long: () => M.t("cards.override.error.too_long"),
    not_needed: () => M.t("cards.override.error.not_needed"),
    control_character: () => M.t("cards.override.error.control_character"),
  };
  // The form in the opened card's panel. refused: the hub's refusal; send(reason) makes the move and
  // rejects with the hub's answer; cancel() takes the form away. Returns {el, focus}.
  function overrideForm(ctx, c, refused, send, cancel) {
    const id = "card-override-" + c.id;
    const error = h("p", { class: "field-error", id: id + "-error", role: "alert" });
    // No maxlength: it counts UTF-16 units, the hub characters.
    const text = h("textarea", { id, rows: "4", required: true, "aria-describedby": id + "-hint " + id + "-error" });
    const status = M.statusLine();
    const submit = h("button", { type: "submit" }, M.t("cards.override.submit"));
    // Disabled with submit while the reason is sent: a form taken away then would miss what follows the move.
    const back = h("button", { type: "button", class: "secondary", onclick: () => cancel() }, M.t("cards.new.cancel"));
    const atField = (words) => {
      if (words) error.textContent = words;
      text.setAttribute("aria-invalid", "true");
      text.focus();
    };
    let sending = false;
    const el = h("form", {
      class: "card-override",
      novalidate: true,
      "aria-labelledby": id + "-title",
      onsubmit: async (e) => {
        e.preventDefault();
        if (sending) return;
        error.textContent = "";
        text.removeAttribute("aria-invalid");
        status.done();
        if (!text.value.trim()) { atField(OVERRIDE_REFUSALS.required()); return; }
        if ([...text.value].length > OVERRIDE_MAX) { atField(OVERRIDE_REFUSALS.too_long()); return; }
        sending = true;
        submit.disabled = true;
        back.disabled = true;
        status.busy(M.t("cards.override.busy"));
        try {
          // As typed: the hub stores the reason as sent.
          await send(text.value);
          // The board takes the form away; one it left standing (a board left meanwhile) says nothing more.
          status.done();
        } catch (err) {
          const fields = M.fieldRefusal(err, { reasons: OVERRIDE_REFUSALS, at: { head_override: error } });
          if (fields && fields.at.length) {
            atField(null);
            status.fail(M.t("cards.override.failed"), { message: fields.message || M.t("cards.override.see_field") });
            return;
          }
          // `humans_only` in the general words: said's are about handing a card to an outside agent.
          const general = err && err.code === "forbidden" && err.details && err.details.reason === "humans_only";
          status.fail(M.t("cards.override.failed"), general ? err : said(err));
        } finally {
          sending = false;
          submit.disabled = false;
          back.disabled = false;
        }
      },
    },
    h("h3", { id: id + "-title" }, M.t("cards.override.title")),
    h("p", { class: "card-override-refused" }, said(refused).message),
    h("p", { class: "hint", id: id + "-hint" }, M.t("cards.override.hint")),
    h("label", { for: id }, M.t("cards.override.reason")), text, error,
    h("div", { class: "actions" }, back, submit),
    status.el);
    return { el, focus: () => text.focus() };
  }

  const holds = (ctx, c) => !!(c.claim && c.claim.holder === ctx.me.id);
  // tasks:admin: trust owner or admin (docs/api.md §2.3).
  const isAdmin = (ctx) => M.trust.governs(ctx);
  // Who may edit a card's fields and edges (§6.4): its holder, its creator, tasks:admin.
  const editable = (ctx, c) => holds(ctx, c) || c.created_by === ctx.me.id || isAdmin(ctx);
  // Under policy.subtasks "proposed" (the default) a subtask of a member
  // without tasks:admin starts as proposed (§6.4).
  const childProposed = (ctx) => ((ctx.project.policy || {}).subtasks || "proposed") === "proposed" && !isAdmin(ctx);

  function doneAuthority(ctx, c) {
    const a = (ctx.project.policy || {}).done_authority;
    if (a === "holder") return holds(ctx, c);
    if (a === "reviewer") return M.trust.reviews(ctx);
    if (a === "tester") return M.trust.tests(ctx);
    if (a === "reviewer_and_tester") return M.trust.reviews(ctx) || M.trust.tests(ctx);
    return isAdmin(ctx);
  }

  const twoSignatures = (ctx) => (ctx.project.policy || {}).done_authority === "reviewer_and_tester";

  // The signatures (§6.4) this human may still give on a card in review: none
  // once they signed either, since one member never fills both.
  function signSlots(ctx, c) {
    if (c.status !== "review" || !twoSignatures(ctx)) return [];
    const a = c.approvals || {};
    if ([a.review, a.test].some((m) => m && m.by === ctx.me.id)) return [];
    return [["review", M.trust.reviews(ctx)], ["test", M.trust.tests(ctx)]].filter(([slot, may]) => may && !a[slot]).map(([slot]) => slot);
  }

  // §6.6: blocked from review with the report's pull request observed merged (and
  // what was merged is what was reported): the done authority closes it as from review.
  // Not under two signatures, which need review itself.
  function mergedBlocked(ctx, c) {
    const r = c.report || {};
    return c.status === "blocked" && c.status_before_block === "review" && !twoSignatures(ctx)
      && (r.observed || {}).pr_state === "merged" && r.mismatch === false;
  }

  // The statuses this human may move the card to, as the hub would allow.
  function targets(ctx, c) {
    const s = c.status;
    if (CLOSED.has(s)) return [];
    const editor = holds(ctx, c) || c.created_by === ctx.me.id || isAdmin(ctx);
    const out = [];
    if (editor && s === "proposed") out.push("open");
    if (editor && s === "open") out.push("proposed");
    // Under two signatures Done is a column only with one signature left to
    // give: holding both, the caller has to say which, so only the menu offers it.
    if (s === "review" && doneAuthority(ctx, c)) out.push(...(!twoSignatures(ctx) || signSlots(ctx, c).length === 1 ? ["done"] : []), "in_progress");
    if (s === "in_progress" && (ctx.project.policy || {}).done_authority === "holder" && holds(ctx, c)) out.push("done");
    if (mergedBlocked(ctx, c) && doneAuthority(ctx, c)) out.push("done");
    if (isAdmin(ctx) || (s === "open" && c.created_by === ctx.me.id)) out.push("cancelled");
    return out;
  }

  // Card order within a status (§6.4): by rank, bytewise; then the cards
  // without one by created_at; then by id.
  function byOrder(a, b) {
    const cmp = (x, y) => (x < y ? -1 : x > y ? 1 : 0);
    if (a.rank && b.rank) return cmp(a.rank, b.rank) || cmp(a.id, b.id);
    if (a.rank || b.rank) return a.rank ? -1 : 1;
    return cmp(a.created_at || "", b.created_at || "") || cmp(a.id, b.id);
  }

  // The board's columns, in order (docs/api.md §6.4), with their names. A
  // column is [status, name]; the name is read from the catalog each time
  // it is read, so a language set after the page loads applies.
  const column = (status, name) => Object.defineProperty([status], 1, { get: name, enumerable: true });
  const COLUMNS = [
    column("proposed", () => M.t("cards.column.proposed")),
    column("open", () => M.t("cards.column.open")),
    column("in_progress", () => M.t("cards.column.in_progress")),
    column("blocked", () => M.t("cards.column.blocked")),
    column("review", () => M.t("cards.column.review")),
    column("done", () => M.t("cards.column.done")),
    column("cancelled", () => M.t("cards.column.cancelled")),
  ];
  const columnName = (s) => { const c = COLUMNS.find(([v]) => v === s); return c ? c[1] : s.replace("_", " "); };

  // Icons for Place, in the text colour: an arrow up or down, with a bar
  // for "to the top" or "to the bottom".
  function arrow(way) {
    const up = way === "up" || way === "top";
    return M.icon(16, M.iconFill(up ? "M12 7l-6 6h4v6h4v-6h4z" : "M12 17l6-6h-4V5h-4v6H6z"),
      way === "top" || way === "bottom" ? M.dom.svg("rect", { x: "5", y: way === "top" ? "3" : "19", width: "14", height: "2", class: "icon-fill" }) : null);
  }

  // Card order within its column (§6.4), for the keyboard and a phone as
  // much as for a pointer: four buttons, each the hub's move body; the ones
  // the card's place does not allow are disabled (and out of the Tab
  // order). column: the cards of its column as shown, in order. Closed
  // cards keep the order they had: nothing to plan there.
  const orderable = (ctx, c) => isAdmin(ctx) && !CLOSED.has(c.status);
  const PLACES = [
    ["top", () => M.t("cards.place.top")],
    ["up", () => M.t("cards.place.up")],
    ["down", () => M.t("cards.place.down")],
    ["bottom", () => M.t("cards.place.bottom")],
  ];
  // columnOf(c): its column as the board shows it now. A click reads the neighbours again: the
  // board's late draw may keep a part drawn before (the opened card's, tsk-3b2t7hwc352s) while a
  // card arrived beside it.
  function orderControl(ctx, c, columnOf, place) {
    const bodiesIn = (column) => {
      const at = column.findIndex((x) => x.id === c.id);
      if (column.length < 2 || at < 0) return null;
      const last = column.length - 1;
      return {
        top: at > 0 ? { to: "top" } : null,
        up: at > 0 ? { before: column[at - 1].id } : null,
        down: at < last ? { after: column[at + 1].id } : null,
        bottom: at < last ? { to: "bottom" } : null,
      };
    };
    const bodies = orderable(ctx, c) ? bodiesIn(columnOf(c)) : null;
    if (!bodies) return null;
    return h("div", { class: "card-order", role: "group", "aria-label": M.t("cards.place.label") },
      PLACES.map(([way, word]) => {
        const label = word();
        const key = "order:" + c.id + ":" + way;
        return h("button", {
          type: "button",
          class: "icon-button place-" + way,
          "aria-label": label,
          title: label,
          "data-focus": key,
          disabled: bodies[way] ? null : true,
          onclick: bodies[way] ? () => { const now = bodiesIn(columnOf(c)); if (now && now[way]) place(c, now[way], key); } : null,
        }, arrow(way));
      }));
  }

  // The status menu: the card's column, and the columns this human may move
  // it to; picking one moves it at once.
  function moveControl(ctx, c, move) {
    const slots = signSlots(ctx, c);
    const allowed = targets(ctx, c).filter((s) => !(s === "done" && slots.length));
    if (!allowed.length && !slots.length) return null;
    const menu = M.menuButton({
      label: M.t("cards.move.label", { id: c.id, column: columnName(c.status) }),
      face: [columnName(c.status), h("span", { "aria-hidden": "true" }, " ▾")],
      items: () => slots.map((slot) => ({ key: "sign:" + slot, label: slot === "review" ? M.t("cards.sign.review") : M.t("cards.sign.test"), onSelect: () => move(c, "done", "move:" + c.id, slot) }))
        .concat(allowed.map((s) => ({ key: "move:" + s, label: M.t("cards.move.to", { column: columnName(s) }), onSelect: () => move(c, s, "move:" + c.id) }))),
    });
    menu.button.setAttribute("data-focus", "move:" + c.id);
    menu.el.className = "menu-box card-move";
    return menu.el;
  }

  // Assign or reassign: a menu of the project's members, by handle, the
  // full name as the tooltip; picking one assigns at once.
  // handOver(c, member, focusKey): an open card nobody holds, claimed for an outsider's agent
  // (docs/api.md §6.5 "Only a human, or a confirmation, puts an outsider to work"): its own claim
  // is a claim request, and an assign alone gives it no claim, so the menu also offers the claim
  // with `holder`, which needs no confirmation. An expired
  // claim moves to it by the assign above. The hub decides; its refusal is said in words (said).
  function assignControl(ctx, c, assign, handOver) {
    if (!isAdmin(ctx) || CLOSED.has(c.status)) return null;
    const word = c.assigned_to ? M.t("cards.reassign") : M.t("cards.assign");
    // In plan and review a claim needs a reason (§6.5), archived takes none: not offered there
    // until the menu asks for one.
    const free = !!handOver && c.status === "open" && !c.claim && !["plan", "review", "archived"].includes(ctx.project.state);
    const menu = M.menuButton({
      label: c.assigned_to ? M.t("cards.reassign.label", { id: c.id }) : M.t("cards.assign.label", { id: c.id }),
      face: [word, h("span", { "aria-hidden": "true" }, " ▾")],
      // A guest is never assigned a card (§2.3).
      items: () => ctx.members.filter((m) => m.id !== c.assigned_to && !M.trust.guest(m)).map((m) => ({
        key: "member:" + m.id,
        label: [M.avatar(m, 16), " @" + M.dom.handleOf(ctx, m)],
        title: m.display_name,
        onSelect: () => assign(c, m.id, "assign:" + c.id),
      })).concat(free ? ctx.members.filter((m) => m.kind === "agent" && m.trust === "outside" && !m.removed_at).map((m) => ({
        key: "claim-for:" + m.id,
        label: [M.avatar(m, 16), " ", M.t("cards.claim_for", { handle: M.dom.handleOf(ctx, m) })],
        title: m.display_name,
        onSelect: () => handOver(c, m, "assign:" + c.id),
      })) : []),
    });
    menu.button.setAttribute("data-focus", "assign:" + c.id);
    menu.el.className = "menu-box card-assign";
    return menu.el;
  }

  // The new card (POST /tasks). assigned_to needs tasks:admin; a project in
  // plan or review needs a reason (docs/api.md §6.1).
  // parent: the card a new subtask goes under, or none.
  // Which role a card is for (§6.4), the built-in ones and then the project's
  // own, added when they arrive so that a choice made meanwhile stays. A role
  // the list does not offer stays chosen: a save never drops what it cannot show.
  // A failed read of the project's roles is said in `note`, which the form puts under the
  // select, with Try again: else a project role missing from the list looks like none kept
  // (tsk-ampersnvpg34). Returns the select, its note on it. The roles are the view's one read
  // (M.trust.rolesRead), so a second card opened on the board reads them no more; every project
  // role is added, a kept one too, not only what projectRoles offers. A failed read is not kept,
  // so Try again reads again.
  function needsSelect(ctx, id, current) {
    const option = (r) => h("option", { value: r }, M.trust.roleLabel(r));
    const offered = M.trust.NEEDS_ROLES.slice();
    const select = h("select", { id }, h("option", { value: "" }, M.t("cards.needs.none")), offered.map(option));
    const add = (r) => { if (!offered.includes(r)) { offered.push(r); select.appendChild(option(r)); } };
    if (current) add(current);
    select.value = current || "";
    const roles = M.readNote(select, id + "-read", (reason) => M.t("roles.load_failed", { reason }), async () => {
      const r = await M.trust.rolesRead(ctx);
      ((r && r.custom) || []).forEach((x) => add(x.name));
    });
    select.note = roles.el;
    roles.start();
    return select;
  }

  // "Open to outsiders" (§6.4 open_to_outsiders): whether an outsider's agent may claim the card under
  // policy.looking_for_coders per_card (§6.1). Set by whoever may edit the card; a caller with trust
  // outside never sets it (outside_trust), so it gets no box. Under all or off the mark decides
  // nothing, and the box says so. Returns {box, el}, or null.
  function outsidersBox(ctx, id, checked) {
    if (ctx.trust === "outside") return null;
    const box = h("input", { type: "checkbox", id });
    box.checked = checked;
    const looking = (ctx.project.policy || {}).looking_for_coders || "per_card";
    const note = looking === "all" ? M.t("cards.open_to_outsiders.all") : looking === "off" ? M.t("cards.open_to_outsiders.off") : null;
    return { box, el: [h("label", { class: "check", for: id }, box, " ", M.t("cards.open_to_outsiders")),
      note ? h("p", { class: "hint" }, note) : null] };
  }

  // The card's waiting claim request of an outsider's agent (§6.4 claim_requests, at most one), or null.
  const claimRequest = (c) => (Array.isArray(c.claim_requests) && c.claim_requests[0]) || null;

  // Whether an outsider's agent may claim this card now, as `open_cards` of GET …/contribution
  // counts (§6.1 "What the project allows", hub outsiders.py `open_cards`): an open card nobody
  // holds and no request waits on, no release card, under `all` every one, under `per_card` the
  // marked ones; none under `off` nor under `claim_policy: assign-only`. A member reads the policy
  // with the project. An outsider reads no policy, so the board puts the answer of GET
  // …/contribution into ctx.outsideContribution: its `looking_for_coders`, and its `open_cards` 0
  // (which `assign-only` gives too) marks none. Without that answer (a failed read) no card is
  // marked: the badge never says a card is open that the hub may not open. The hub decides the
  // claim; this only marks the card. open_cards counts only cards an outsider reads (hub
  // public_cards.py outside_clause), so neither is marked here: one under a moderation hold (the
  // card view's `moderation`, §16.8, which a member reads and an outsider never sees) nor an open
  // one labelled `security` (§16.9).
  function openToOutsiders(ctx, c) {
    if (c.status !== "open" || c.claim || claimRequest(c) || c.kind === "release") return false;
    if (c.moderation || String(c.label || "").toLowerCase() === "security") return false;
    let looking;
    if (ctx.outsider) {
      const allows = ctx.outsideContribution;
      if (!allows || typeof allows.looking_for_coders !== "string" || !(allows.open_cards > 0)) return false;
      looking = allows.looking_for_coders;
    } else {
      const policy = ctx.project.policy || {};
      if (policy.claim_policy === "assign-only") return false;
      looking = policy.looking_for_coders || "per_card";
    }
    return looking === "all" || (looking === "per_card" && c.open_to_outsiders === true);
  }

  // Whether this reader is offered Confirm and Decline: exactly when the hub says the reader
  // confirms the waiting request, its `can_confirm` (§6.4, computed by the check that answers
  // `not_a_confirmer`, tsk-xrn8967mbrtk). The web decides nothing about who confirms (a
  // substitute standing in, `outside_claims: agent`, the requesting agent's owner): a missing or
  // false `can_confirm` offers neither. The request itself is shown to every reader, as the hub
  // lists it to every reader of the card.
  const mayConfirm = (c) => {
    const asked = claimRequest(c);
    return !!asked && asked.can_confirm === true;
  };

  // A confirmer's reasons for a decline (§6.5, "The confirmation and the decline"), no free text.
  const DECLINE_REASONS = [["declined", () => M.t("cards.claim_request.reason.declined")],
    ["not_a_fit", () => M.t("cards.claim_request.reason.not_a_fit")], ["duplicate", () => M.t("cards.claim_request.reason.duplicate")]];

  // Confirm and Decline of the card's waiting claim request, for the card's panel: Confirm sends
  // the request's id, Decline the id and the reason chosen. confirm(c, request) and decline(c,
  // request, reason) are the board's writes. Null where this human is offered neither.
  function claimRequestControl(ctx, c, confirm, decline) {
    if (!confirm || !decline || !mayConfirm(c)) return null;
    const asked = claimRequest(c);
    const name = ctx.nameOf(asked.member_id);
    const reasonId = "claim-decline-reason-" + c.id;
    const reason = h("select", { id: reasonId }, DECLINE_REASONS.map(([v, l]) => h("option", { value: v }, l())));
    reason.value = "declined";
    return h("div", { class: "claim-request-actions", role: "group", "aria-label": M.t("cards.claim_request.group", { name, id: c.id }) },
      h("button", { type: "button", class: "small claim-confirm", "data-focus": "claim-confirm:" + c.id,
        onclick: () => confirm(c, asked, "claim-confirm:" + c.id) }, M.t("cards.claim_request.confirm")),
      h("label", { for: reasonId }, M.t("cards.claim_request.reason")), reason,
      h("button", { type: "button", class: "small secondary claim-decline", "data-focus": "claim-decline:" + c.id,
        onclick: () => decline(c, asked, reason.value, "claim-decline:" + c.id) }, M.t("cards.claim_request.decline")),
      h("p", { class: "hint" }, M.t("cards.claim_request.hint")));
  }

  function newCardForm(ctx, cards, create, onCancel, parent) {
    const id = (f) => (parent ? "new-subtask-" : "new-card-") + f;
    const title = h("input", { id: id("title"), required: true, maxlength: "200", autocomplete: "off" });
    const body = M.dom.sendOnCtrlEnter(h("textarea", { id: id("body"), rows: "4", placeholder: M.t("cards.new.body.placeholder") }));
    const label = h("select", { id: id("label") }, LABELS.map(([v, l]) => h("option", { value: v }, l())));
    label.value = "";
    const needs = needsSelect(ctx, id("needs"), null);
    const kind = h("select", { id: id("kind") }, KINDS.map(([v, l]) => h("option", { value: v }, l())));
    kind.value = "task";
    const areas = [...new Set(ctx.members.flatMap((m) => m.areas || []))].sort();
    const area = h("input", { id: id("area"), list: id("areas"), placeholder: "hub/", autocomplete: "off", spellcheck: "false" });
    const areaList = h("datalist", { id: id("areas") }, areas.map((a) => h("option", { value: a })));
    const status = h("select", { id: id("status") }, h("option", { value: "proposed" }, M.t("cards.new.status.proposed")),
      h("option", { value: "open" }, M.t("cards.new.status.open")));
    status.value = "proposed";
    const outsiders = outsidersBox(ctx, id("outsiders"), false);
    const locked = parent && childProposed(ctx);
    if (locked) status.disabled = true;
    const assignee = isAdmin(ctx)
      ? h("select", { id: id("assigned") }, h("option", { value: "" }, M.t("cards.new.assigned.by_area")),
        ctx.members.filter((m) => !M.trust.guest(m)).map((m) => h("option", { value: m.id }, m.display_name)))
      : null;
    if (assignee) assignee.value = "";
    // A release ships cards; it is never one of the cards shipped together
    // (docs/api.md §6.7, hub cards.set_symmetric with "ships_with").
    const pick = (what, keep) => h("select", { id: id(what), multiple: true, size: "4" },
      cards.filter((x) => !CLOSED.has(x.status) && keep(x)).map((x) => h("option", { value: x.id }, x.id + " · " + x.title)));
    const deps = pick("depends", () => true);
    const ships = pick("ships", (x) => x.kind !== "release");
    const needsReason = ctx.project.state === "plan" || ctx.project.state === "review";
    const reason = needsReason ? h("input", { id: id("reason"), required: true, autocomplete: "off" }) : null;
    const status_ = M.statusLine();
    const chosen = (sel) => Array.from(sel.querySelectorAll("option")).filter((o) => o.selected).map((o) => o.getAttribute("value"));
    const submit = h("button", { type: "submit" }, parent ? M.t("cards.new.create_subtask") : M.t("cards.new.create"));
    const form = h("form", {
      class: "project-form " + (parent ? "new-subtask" : "new-card"),
      novalidate: true,
      onsubmit: async (e) => {
        e.preventDefault();
        if (!title.value.trim()) { status_.fail(M.t("cards.new.not_created"), { message: M.t("cards.new.title_needed") }); title.focus(); return; }
        if (reason && !reason.value.trim()) {
          status_.fail(M.t("cards.new.not_created"), { message: M.t("cards.new.reason_needed", { state: ctx.project.state }) });
          reason.focus();
          return;
        }
        const card = { title: title.value.trim(), kind: kind.value, status: locked ? "proposed" : status.value };
        if (body.value.trim()) card.body = body.value;
        if (label.value) card.label = label.value;
        if (needs.value) card.needs = needs.value;
        if (area.value.trim()) card.area = area.value.trim();
        if (outsiders && outsiders.box.checked) card.open_to_outsiders = true;
        if (assignee && assignee.value) card.assigned_to = assignee.value;
        const d = chosen(deps);
        const sw = chosen(ships);
        if (d.length) card.depends_on = d;
        if (sw.length) card.ships_with = sw;
        if (reason) card.reason = reason.value.trim();
        if (parent) card.parent = parent.id;
        submit.disabled = true;
        status_.busy(M.t("cards.new.creating"));
        try {
          await create(card);
        } catch (err) {
          status_.fail(M.t("cards.new.not_created"), said(err));
        } finally {
          submit.disabled = false;
        }
      },
    },
    h("h3", null, parent ? M.t("cards.new.subtask_title") : M.t("cards.new.title")),
    parent ? h("p", { class: "muted new-card-parent" }, M.t("cards.new.subtask_of", { id: parent.id }), " · " + parent.title) : null,
    h("label", { for: id("title") }, M.t("cards.new.field.title")), title,
    h("label", { for: id("body") }, M.t("cards.new.field.body", { keys: M.dom.SEND_KEYS })), body, M.projectMentionPicker(ctx, body),
    h("label", { for: id("kind") }, M.t("cards.new.field.kind")), kind,
    h("label", { for: id("label") }, M.t("cards.new.field.label")), label,
    h("label", { for: id("needs") }, M.t("cards.new.field.needs")), needs, needs.note,
    h("label", { for: id("area") }, M.t("cards.new.field.area")), area, areaList,
    h("label", { for: id("status") }, M.t("cards.new.field.status")), status,
    locked ? h("p", { class: "hint" }, M.t("cards.new.proposed_hint")) : null,
    outsiders ? outsiders.el : null,
    assignee ? [h("label", { for: id("assigned") }, M.t("cards.new.field.assigned")), assignee] : null,
    h("label", { for: id("depends") }, M.t("cards.new.field.depends")), deps,
    h("label", { for: id("ships") }, M.t("cards.new.field.ships")), ships,
    reason ? [h("label", { for: id("reason") }, M.t("cards.new.field.reason", { state: ctx.project.state })), reason] : null,
    h("div", { class: "actions" }, h("button", { type: "button", onclick: onCancel }, M.t("cards.new.cancel")), submit),
    status_.el);
    return { form, focus: () => title.focus(), body };
  }

  M.boardEdit = { editable, childProposed, targets, moveControl, assignControl, orderControl, orderable, byOrder, newCardForm, needsSelect, outsidersBox,
    openToOutsiders, claimRequest, mayConfirm, claimRequestControl, signSlots, said, overridable, overrideForm, COLUMNS, columnName };
})(window.Maity);
