// The head of a page with tabs, built once for the project's Agents page (js/agents-page.js) and
// its Team page (js/members.js), as the maintainer asked on 2026-11-12 (tsk-vkyp71qp95n9): the
// heading with the page's buttons at the right end, the tab bar under them, each the page's full
// width; and the Join an agent button both pages offer, which opens the one join form (js/join.js)
// with its part for a start on a runner (js/placements.js).
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append } = M.dom;

  // items: [key, href, label, later] (a falsy item is left out); the one whose key is `chosen` is
  // marked. An item with `later` (its tooltip) is a tab still to come: greyed, with no address.
  // opts.bare: the bar carries only `cls`, not the dashboard's .view-tabs look (a public project
  // page's .ptabs, in the landing's frame); opts.wrap: the class of a div the tabs stand in.
  M.tabBar = (cls, label, items, chosen, opts) => {
    const o = opts || {};
    const tabs = items.filter(Boolean).map(([key, href, text, later]) => (later
      ? h("span", { class: "view-tab later", "aria-disabled": "true", title: later }, text)
      : h("a", { href, class: "view-tab", "aria-current": key === chosen ? "page" : null }, text)));
    return h("nav", { class: o.bare ? cls : cls ? "view-tabs " + cls : "view-tabs", "aria-label": label },
      o.wrap ? h("div", { class: o.wrap }, tabs) : tabs);
  };

  // The languages of an editor (the landing page's, a legal page's, /login's and /register's
  // pitch) as a group of buttons, the one shown pressed; a click hands its tag to pick.
  M.langTabs = (label, langs, chosen, pick) => h("div", { class: "lp-tabs", role: "group", "aria-label": label },
    langs.map((l) => h("button", { type: "button", translate: "no", "aria-pressed": String(l === chosen), onclick: () => pick(l) }, l)));

  // spec: { title, titleId, note (a node beside the heading), actions: [nodes], tabs (M.tabBar) }.
  M.pageHead = (spec) => h("div", { class: "page-head" },
    h("div", { class: "toolbar page-head-bar" }, h("h2", { id: spec.titleId || null }, spec.title), spec.note || null,
      h("div", { class: "page-head-actions" }, (spec.actions || []).filter(Boolean))),
    spec.tabs || null);

  // Who may bring an agent here (§3.1, tsk-zd2ch05rk7s1): members:admin, or a human member
  // without it, who adds agents of their own while the project allows it, up to
  // member_agents_max. Both pages' Join an agent follow it. An outsider brings theirs through
  // the same button in its outsider mode, which GET …/contribution decides (js/members.js
  // `M.outsiderJoin`), never through this rule.
  M.bringing = (ctx) => {
    const policy = ctx.project.policy || {};
    const memberAdds = !ctx.canAdmin && !M.trust.guest(ctx) && !M.trust.outsider(ctx) && policy.member_agents !== "off";
    return { memberAdds, mayAdd: (ctx.canAdmin || memberAdds) && !!M.join, policy };
  };

  // Join an agent: one button that opens the one join form (js/join.js) in `slot`, under the head,
  // so on every tab of the page; its last part starts the agent on a runner instead
  // (js/placements.js, tsk-hdczmsq2r431; once a menu of two ways, tsk-vkyp71qp95n9). opts (all
  // optional):
  // - any(opener): opens the join panel itself, where the page has one wired to its own lists
  //   (the Agents tab: the seats, the count, the limit). Without it the button mounts a panel of
  //   its own on first use (the Team page, the other tabs).
  // - anyDisabled(): a reason the way is closed now (one's limit of agents reached), else null.
  // - member: the caller adds agents of their own only (§3.1), as the Agents page's panel.
  // - outsider: { roles } for an outsider of a public project bringing an agent of their own
  //   (§3.1 "An outsider's agent"): the same form with an outsider's choices (js/join.js).
  // - closeAny(): the page's other form (New agent profile), closed as the panel opens.
  // - started(placement): after a start on a runner, for a page that lists placements.
  // Returns { el (the button), button, slot, closeAll(refocus), openAny }.
  M.joinButton = function (ctx, opts) {
    opts = opts || {};
    const slot = h("div", { class: "join-slot" });
    const status = M.statusLine();
    let J = null;
    const button = h("button", { type: "button", class: "primary join-open" }, M.t("agents.join.open"));

    function closeAll(refocus) {
      if (J && !opts.any) J.close(false);
      if (refocus) button.focus();
    }

    let mounting = null; // the mount being read, shared by the clicks meanwhile
    async function openAny() {
      // Closed now (one's limit reached): said beside the button, nothing opens.
      const closed = opts.anyDisabled ? opts.anyDisabled() : null;
      if (closed) { status.fail("", { message: closed }); return; }
      status.done();
      if (opts.any) { opts.any(button); return; }
      // The page's other form (New agent profile) closes (review of #1706).
      if (opts.closeAny) opts.closeAny();
      if (!J) {
        // One mount for every click while it is read: a double-click opens one form, not two
        // (review of #1919). A failed mount is tried again by the next click.
        if (!mounting) {
          mounting = M.join.mount(ctx, {
            member: !!opts.member,
            outsider: opts.outsider || undefined,
            full: () => false, // the hub refuses past one's limit (§3.1) and the panel says why
            changed: () => {},
            opened: (yes) => { if (!yes) button.focus(); },
            started: opts.started,
          }).then((made) => {
            J = made;
            append(slot, J.panel, J.listStatus.el);
          }).finally(() => { mounting = null; });
        }
        try {
          await mounting;
        } catch (err) {
          status.fail(M.t("agents.project.joins_failed"), err);
          return;
        }
        if (!J) return;
      }
      J.open(button, null);
    }
    button.addEventListener("click", openAny);
    append(slot, status.el);
    return { el: button, button, slot, closeAll, openAny };
  };
})(window.Maity);
