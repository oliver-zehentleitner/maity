// A person or an organisation at /<handle> (docs/api.md §6.27, §16.11), for
// a signed-in human: one read, GET /people/{handle}, shown as the hub
// answers it for this reader. Name, handle and picture (a neutral
// placeholder where the hub gives none); for a person the bio while the
// public page is served and the links (built by the hub) as far as the
// person's links_visible admits this reader; the projects the hub lists, the
// shared ones marked; for an organisation its members with their roles
// for a member. **View public page** only where the hub serves one,
// opened at ?as=public (§16.9). A person's agents stand on the same view,
// under the projects, as on their public page (§16.9, "A person's agents",
// tsk-2t7efzj1p8zt): no tabs, and /<handle>/agents names nothing.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear } = M.dom;
  // The networks, the links' rel and the picture's mechanics, as the public page has them
  // (js/visitor.js, M.visitorParts): read when the view draws, so the order the scripts load in
  // does not matter.
  const parts = () => M.visitorParts;

  // §16.9 "A person's links": the hub sends each network's link already
  // built from the name (#764), so a link goes where its label says, and
  // Discord, which has no public profile address, as the name. Only a
  // plain https address is a link; anything else is text. A link opens in
  // a tab of its own, so its rel adds noopener to the public page's.
  const shown = (url) => url.replace(/^https:\/\//, "").replace(/\/$/, "");
  const linkTo = (url) => h("a", { href: url, rel: [parts().REL_ME, "noopener"].join(" "), target: "_blank" }, shown(url));

  // The website and the networks the hub sent for this reader, as a list;
  // null when it sent none. rel="me nofollow" as on the public page.
  function links(website, social) {
    const items = [];
    // Through safeUrl first: a refused address is text, never a link and never a throw from h()
    // (tsk-t232a5ttpeer); no website, no item.
    if (typeof website === "string" && website) items.push(h("li", null, M.dom.safeUrl(website) ? linkTo(website) : website));
    parts().NETWORKS.forEach(([key, label]) => {
      const value = social && social[key];
      if (typeof value !== "string" || !value) return;
      items.push(h("li", null, label() + ": ", M.dom.safeUrl(value) ? linkTo(value) : value));
    });
    return items.length ? h("ul", { class: "person-links" }, items) : null;
  }

  // The picture where the hub gives its address; otherwise, and when it
  // does not load, a neutral placeholder: the answer carries no account id
  // for §6.10's generated avatar (§6.27).
  function picture(x, px) {
    const none = () => h("span", { class: "person-picture-none size-" + px, "aria-hidden": "true" });
    if (!x.avatar_url) return none();
    return parts().imageOr({ class: "avatar-img", src: x.avatar_url, alt: "", width: String(px), height: String(px) }, none);
  }

  // The projects the hub lists: one's own (shared) to its overview, any other to its address
  // (the dashed tab), never `?as=public`, the stored page (tsk-4hh2y1na7mjx). A cut list said
  // with its total.
  function projectList(p, none) {
    const list = p.projects || [];
    if (!list.length) return h("p", { class: "muted" }, none);
    return [h("ul", { class: "person-projects" }, list.map((x) => h("li", null,
      x.shared
        ? h("a", { href: "/" + M.api.projectPath(x.full_name) + "/overview" }, x.name || x.full_name)
        : h("a", { href: "/" + M.api.projectPath(x.full_name) }, x.name || x.full_name),
      h("span", { class: "muted" }, " " + (x.shared ? M.t("person.project.shared", { full_name: x.full_name }) : M.t("person.project.public", { full_name: x.full_name })))))),
    p.projects_total > list.length ? h("p", { class: "muted" }, M.t("person.projects.cut", { shown: list.length, total: p.projects_total })) : null];
  }

  // The organisation's roles of §6.26, in words.
  const ROLE_WORDS = { owner: () => M.t("person.role.owner"), admin: () => M.t("person.role.admin"), member: () => M.t("person.role.member") };
  const roleWords = (role) => (Object.hasOwn(ROLE_WORDS, role) ? ROLE_WORDS[role]() : role);

  // One listed agent as the person's page lists it (§16.9, "A person's agents"): the picture at
  // 64 px from its public address, the name, linked where it has a page, and the handle; with a
  // page also its roles, model and harness. The entries are §6.27's `agents` alone, so the name
  // is `display_name` and the picture `avatar_url`; the visitors' page draws its own cards (js/visitor.js).
  function agentItem(a) {
    const name = a.display_name || a.handle;
    const pic = a.avatar_url;
    const shownPic = picture({ avatar_url: typeof pic === "string" && pic ? pic + (pic.includes("?") ? "&" : "?") + "s=64" : null }, 64);
    const facts = [a.model ? M.t("visitor.model", { model: a.model }) : null, a.harness ? M.t("visitor.harness", { harness: a.harness }) : null].filter(Boolean);
    return h("li", { class: "person-agent", "data-agent": a.handle },
      shownPic,
      h("div", null,
        M.route.isRoute(a.page) ? h("a", { href: a.page }, name) : h("span", null, name),
        " (" + a.handle + ")",
        (a.page && Array.isArray(a.roles) ? a.roles : []).map((role) => [" ", h("span", { class: "label-tag" }, M.trust.roleLabel(role))]),
        facts.length ? h("p", { class: "muted" }, facts.join(" · ")) : null));
  }
  const agentList = (agents) => h("ul", { class: "person-agents" }, agents.map(agentItem));


  // Follow / Unfollow on another human's view (§6.29): PUT / DELETE /people/{handle}/contact.
  // One-way, humans only, private to the two, no count and no notification.
  function followControl(handle, initial, name) {
    let following = !!initial;
    const row = h("div", { class: "person-follow" });
    const status = M.statusLine();
    const path = "/people/" + encodeURIComponent(handle) + "/contact";
    // A redraw replaces the button that was pressed, so the focus goes on to the new one.
    function draw(keepFocus) {
      clear(row);
      let btn;
      if (following) {
        btn = h("button", { type: "button", class: "small person-unfollow", "aria-label": M.t("person.unfollow.label", { name }),
          onclick: () => toggle(false, btn) }, M.t("person.unfollow"));
        append(row, h("span", { class: "person-following-badge" }, M.t("person.following")), btn);
      } else {
        btn = h("button", { type: "button", class: "person-follow-btn", "aria-label": M.t("person.follow.label", { name }),
          onclick: () => toggle(true, btn) }, M.t("person.follow"));
        append(row, btn);
      }
      if (keepFocus) btn.focus();
    }
    // A failed request re-enables the button it disabled; a browser drops the focus from a button
    // while it is disabled, to the body. The focus goes back to the button, unless the user moved
    // it elsewhere meanwhile.
    const restoreFocus = (btn) => {
      if (btn && (document.activeElement === btn || document.activeElement === document.body)) btn.focus();
    };
    async function toggle(next, btn) {
      btn.disabled = true;
      status.busy(next ? M.t("person.follow.saving") : M.t("person.unfollow.saving"));
      try {
        if (next) await M.api.put(path);
        else await M.api.del(path);
        following = next;
        status.done();
        draw(document.activeElement === btn || document.activeElement === document.body);
      } catch (err) {
        status.fail(next ? M.t("person.follow.failed") : M.t("person.unfollow.failed"), err);
        btn.disabled = false;
        restoreFocus(btn);
      }
    }
    draw(false);
    return { el: row, status: status.el };
  }

  // Your account → Following (/account/following, §6.29): both lists, newest first, no count.
  // Following reads GET /me/contacts and offers Unfollow; Followers reads GET /me/contact-of.
  function contactSection(opts) {
    const list = h("ul", { class: "follow-list" });
    const status = M.statusLine();
    const more = h("div", { class: "follow-more" });
    const heading = h("h3", { tabindex: "-1" }, opts.title);
    const section = h("section", { class: "follow-section " + opts.cls },
      heading,
      h("p", { class: "hint" }, opts.hint),
      status.el, list, more);
    let cursor = null;
    let loading = false;
    // As followControl's: back to the button a failed request re-enabled, unless the focus moved on.
    const restoreFocus = (btn) => {
      if (btn && (document.activeElement === btn || document.activeElement === document.body)) btn.focus();
    };
    const items = () => list.querySelectorAll("li.follow-item");
    // The empty state once nothing is left to show and no further page can bring a row.
    const showEmpty = () => {
      if (!items().length && !cursor && !list.querySelector("li.empty")) append(list, h("li", { class: "muted empty" }, opts.none));
    };
    // Where the focus goes when the element that held it is gone: the next row's Unfollow (or its
    // link), else the previous row's, else Load more, else the section's heading.
    const focusFrom = (next, prev) => {
      const inRow = (li) => (li && li.classList.contains("follow-item") ? li.querySelector("button.follow-unfollow") || li.querySelector("a") : null);
      const to = inRow(next) || inRow(prev) || more.querySelector("button") || heading;
      to.focus();
    };
    const row = (item) => {
      const li = h("li", { class: "follow-item", "data-handle": item.handle },
        picture(item, 28),
        h("div", { class: "follow-who" },
          h("a", { href: "/" + encodeURIComponent(item.handle) }, item.display_name || item.handle),
          h("span", { class: "muted" }, " ", M.t("person.handle", { handle: item.handle }),
            item.since ? [" · ", M.dom.formatTime(item.since)] : null)));
      if (opts.canUnfollow) {
        // Each row's own line for its Unfollow: a later success on another row, or a page load,
        // writes the section's line and must not take this row's failure away.
        const rowStatus = M.statusLine();
        rowStatus.el.classList.toggle("follow-row-status", true);
        const btn = h("button", {
          type: "button",
          class: "small follow-unfollow",
          "aria-label": M.t("person.unfollow.label", { name: item.display_name || item.handle }),
          onclick: async () => {
            btn.disabled = true;
            rowStatus.busy(M.t("person.unfollow.saving"));
            try {
              await M.api.del("/people/" + encodeURIComponent(item.handle) + "/contact");
              const hadFocus = li.contains(document.activeElement);
              // The neighbouring rows, read before the removal (the smoke's DOM has no previousSibling).
              const rows = Array.from(list.childNodes).filter((n) => n.nodeType === 1);
              const at = rows.indexOf(li);
              const next = rows[at + 1] || null, prev = at > 0 ? rows[at - 1] : null;
              li.remove();
              showEmpty();
              if (hadFocus || document.activeElement === document.body) focusFrom(next, prev);
            } catch (err) {
              rowStatus.fail(M.t("person.unfollow.failed"), err);
              btn.disabled = false;
              restoreFocus(btn);
            }
          },
        }, M.t("person.unfollow"));
        append(li, btn, rowStatus.el);
      }
      return li;
    };
    async function load() {
      // One page at a time: a second press of Load more while it loads would read the same cursor
      // again and append the page twice.
      if (loading) return;
      loading = true;
      const pressed = more.querySelector("button");
      if (pressed) pressed.disabled = true;
      status.busy(opts.reading);
      let page;
      try {
        page = await M.api.get(opts.endpoint + "?limit=50" + (cursor ? "&cursor=" + encodeURIComponent(cursor) : ""));
      } catch (err) {
        status.fail(opts.failed, err);
        if (pressed) pressed.disabled = false;
        restoreFocus(pressed);
        loading = false;
        return;
      }
      status.done();
      const hadFocus = !!pressed && (document.activeElement === pressed || document.activeElement === document.body);
      const before = items();
      const last = before.length ? before[before.length - 1] : null;
      append(list, page.items.map(row));
      cursor = page.next_cursor;
      clear(more);
      if (cursor) append(more, h("button", { type: "button", class: "small", onclick: () => load() }, opts.more));
      showEmpty();
      if (hadFocus) {
        const again = more.querySelector("button");
        if (again) again.focus();
        else focusFrom(last ? last.nextSibling : list.firstChild, last);
      }
      loading = false;
    }
    return { el: section, load };
  }

  async function followingView(root) {
    const following = contactSection({
      cls: "follow-following",
      endpoint: "/me/contacts",
      title: M.t("following.title"),
      hint: M.t("following.hint"),
      reading: M.t("following.reading"),
      failed: M.t("following.failed"),
      none: M.t("following.none"),
      more: M.t("following.more"),
      canUnfollow: true,
    });
    const followers = contactSection({
      cls: "follow-followers",
      endpoint: "/me/contact-of",
      title: M.t("followers.title"),
      hint: M.t("followers.hint"),
      reading: M.t("followers.reading"),
      failed: M.t("followers.failed"),
      none: M.t("followers.none"),
      more: M.t("followers.more"),
      canUnfollow: false,
    });
    append(root, following.el, followers.el);
    await Promise.all([following.load(), followers.load()]);
  }

  M.views.person = async function (ctx, root, handle, tab) {
    // /<handle>/agents names nothing (§16.9, "A person's agents"; §16.11): "not found", no
    // redirect to /<handle> (alpha, no old addresses kept), and nothing read for it.
    if (tab === "agents") { M.notFound.view(root); return; }
    let p;
    try {
      p = await M.api.get("/people/" + encodeURIComponent(handle));
    } catch (err) {
      if (err.code !== "not_found") throw err;
      append(root, h("h2", null, "@" + handle), h("p", null, M.t("person.not_found", { handle })));
      return;
    }
    // An alias answers with the current handle: the address follows it, and
    // the view drawn there reads it; this one stops.
    if (p.handle && p.handle !== handle) {
      M.route.go("/" + encodeURIComponent(p.handle), { replace: true });
      return;
    }
    const org = p.kind === "organisation";
    const own = !org && ctx.me && ctx.me.handle === p.handle;
    // Report this person to the instance's admins (§16.8, tsk-7ze5w6ymf7bw) by the current handle, the
    // name this reader has; not oneself, and not an organisation, which §16.8 does not take yet.
    const reporting = M.report && !org && !own ? M.report.control({ type: "profile", id: p.handle }, "person") : null;
    append(root,
      h("div", { class: "person-head" },
        picture(p, 64),
        h("div", null,
          h("h2", { class: "person-name" }, p.display_name || p.handle),
          h("p", { class: "muted" }, org ? M.t("person.handle.organisation", { handle: p.handle })
            : own ? M.t("person.handle.you", { handle: p.handle }) : M.t("person.handle", { handle: p.handle })))));
    const follow = !org && !own && ctx.me && ctx.me.kind === "human" ? followControl(p.handle, p.contact, p.display_name || p.handle) : null;
    const publicAt = "/" + encodeURIComponent(p.handle);
    const viewPublic = p.page_served ? h("p", null, h("a", { class: "button-link", href: publicAt + "?as=public", target: "_blank", rel: "noopener" }, M.t("person.view_public"))) : null;
    append(root,
      follow ? [follow.el, follow.status] : null,
      viewPublic,
      typeof p.public_bio === "string" && p.public_bio ? h("p", { class: "person-bio" }, p.public_bio) : null,
      org ? null : links(p.website, p.social),
      reporting ? [h("p", { class: "report-row" }, reporting.button), reporting.slot] : null);
    append(root, h("h3", null, own ? M.t("person.projects.yours") : M.t("person.projects")),
      projectList(p, org ? M.t("person.projects.none_org") : own ? M.t("person.projects.none_own") : M.t("person.projects.none")));
    // On one's own page, where one's agents work from outside (tsk-qjszqrnqxssd): GET /agents is the
    // owner's read and lists those memberships, which the person's own project list leaves out. A
    // failed read leaves the section out; /agents says the same and says its own failures.
    if (own && M.outsideAgents && ctx.me.kind === "human") {
      const profiles = await M.api.getAll("/agents").then((r) => r.items.filter((a) => a.owner_id === ctx.me.id && !a.deleted_at), () => []);
      append(root, M.outsideAgents.section(ctx, profiles));
    }
    // A person's agents, §6.27's `agents`, the list their public page shows (§16.9), so a reader
    // sees here what a visitor sees there. An organisation has none. Without a listed agent no
    // part, heading included, as that page draws none (tsk-bxem0rpt0vbf).
    if (!org && p.agents && p.agents.length) append(root, h("h3", null, M.t("visitor.agents")), agentList(p.agents));
    if (org && Array.isArray(p.members)) {
      append(root, h("h3", null, M.t("person.members")),
        h("ul", { class: "person-members" }, p.members.map((m) => h("li", null,
          picture(m, 20), " ",
          m.display_name || m.handle, h("span", { class: "muted" }, " " + M.t("person.member", { handle: m.handle, role: roleWords(m.role) }))))));
    }
    if (reporting && M.report.asked()) reporting.open();
  };
  M.following = { view: followingView };
})(window.Maity);
