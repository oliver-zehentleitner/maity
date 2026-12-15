// The @ picker (docs/api.md §8.6): typing @ in a text the hub scans offers
// the project's members by handle, from GET /projects/{owner}/{slug}/members, which
// the writer may already read. It only helps to type a handle: the hub
// resolves mentions at write time, and nothing the picker knows is sent.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear } = M.dom;

  const SHOWN = 8;
  // The letters of an agent instance's id (§6.17, hub/src/maity_hub/ids.py INSTANCE_RE), written
  // once for every pattern that holds one: a mention's #id, the picker's typed #, and
  // M.mentionPattern.INSTANCE, which js/member-ref.js tests an id with (tsk-z35f1csb31jx).
  const ID_LETTERS = "[2-9a-hjkmnp-z]";
  M.mentionPattern = { INSTANCE: new RegExp("^" + ID_LETTERS + "{4,5}$") };
  // An @ that starts a mention: at the start or after a character that is
  // none of [A-Za-z0-9_.@/+-] (§8.6), followed by what is typed so far.
  // One "/" may follow: the long form owner/handle (§8.6). A "#" after the
  // handle starts an agent instance's id (§6.17): the picker then offers
  // that agent's instances (the maintainer, tsk-bczgjkfpw1wg).
  const TYPED = new RegExp("(^|[^A-Za-z0-9_.@/+-])@([a-z0-9-]*(?:/[a-z0-9-]*)?)(?:#(" + ID_LETTERS + "*))?$");
  let serial = 0;

  // A mention as hub/src/maity_hub/mentions.py scans one (§8.6): what may not stand right before
  // its @, the run of [a-z0-9-] after it, an instance's #id right after the name, what may not
  // stand right after it, the group words. Sticky, so a scan reads at an index without a slice.
  const NOT_BEFORE = /[A-Za-z0-9_.@/+-]/;
  const NOT_AFTER = /[A-Za-z0-9_]/;
  const RUN = /[a-z0-9-]+/y;
  const SUFFIX = new RegExp("#(" + ID_LETTERS + "{4,5})", "y");
  const FENCE = /(`{3,}|~{3,})/y;
  const GROUP_WORDS = ["all", "here", "everyone", "owner"];
  const stick = (re, text, at) => { re.lastIndex = at; return re.exec(text); };

  // The code in a text as the hub reads it for mentions (§8.6, mentions.py `code_ranges`): fenced
  // blocks, from a line that starts with three or more backticks or tildes (no indent) to the
  // next line that starts with the same character at least as often, whatever follows on it
  // (tsk-qd6wha3y97xt), or the end; then, outside them, inline spans, a run of n backticks to
  // the next run of exactly n, an unclosed run plain text. Lines end at "\n" alone, a "\r"
  // before it is the line's. [start, end) in UTF-16 indices, as a caret counts, in order.
  // One pass each (tsk-z35f1csb31jx): every run's closer is found from a table built once
  // per stretch between blocks, where a search from each run grew with the square of the runs.
  // js/markdown.js draws fences by CommonMark instead (context/rendering.md, 854c8122).
  function codeRanges(text) {
    const blocks = [];
    let open = null;
    for (let at = 0; at < text.length;) {
      const nl = text.indexOf("\n", at);
      const end = nl < 0 ? text.length : nl + 1;
      const run = stick(FENCE, text, at);
      if (!open) {
        if (run) open = { ch: run[1][0], n: run[1].length, start: at };
      } else if (run && run[1][0] === open.ch && run[1].length >= open.n) {
        blocks.push([open.start, end]);
        open = null;
      }
      at = end;
    }
    if (open) blocks.push([open.start, text.length]);
    const ticks = [];
    for (const m of text.matchAll(/`+/g)) ticks.push({ i: m.index, n: m[0].length });
    const ranges = [];
    let t = 0;
    blocks.concat([null]).forEach((block) => {
      const stop = block ? block[0] : text.length;
      const runs = [];
      for (; t < ticks.length && ticks[t].i < stop; t += 1) runs.push(ticks[t]);
      // next[k]: the index of the next run as long as run k, -1 for none.
      const next = new Array(runs.length);
      const seen = new Map();
      for (let k = runs.length - 1; k >= 0; k -= 1) {
        next[k] = seen.has(runs[k].n) ? seen.get(runs[k].n) : -1;
        seen.set(runs[k].n, k);
      }
      for (let k = 0; k < runs.length;) {
        if (next[k] < 0) { k += 1; continue; }
        const close = runs[next[k]];
        ranges.push([runs[k].i, close.i + close.n]);
        k = next[k] + 1;
      }
      if (!block) return;
      ranges.push(block);
      while (t < ticks.length && ticks[t].i < block[1]) t += 1;
    });
    return ranges;
  }
  const inCode = (text, caret) => codeRanges(text).some(([a, b]) => caret > a && caret < b + 1 && caret <= b);
  M.mentionCode = codeRanges;

  // A text with its code blanked: every character in a code range but a line end turned into a
  // space, so every index stays where it was (§8.6).
  M.mentionWithoutCode = function (text) {
    let out = "";
    let at = 0;
    codeRanges(text).forEach(([a, b]) => {
      out += text.slice(at, a) + text.slice(a, b).replace(/[^\n]/g, " ");
      at = b;
    });
    return out + text.slice(at);
  };

  // Every mention the hub's `candidates` takes, before any member is looked up (§8.6): an @
  // after a boundary, the whole run of [a-z0-9-] after it with a trailing "-" not part of it, or
  // the global name owner/handle judged whole (a boundary missing after it makes it no mention,
  // never a short one); an instance's #id right after the name when a boundary follows the id;
  // a letter, digit or _ right after the mention makes it none. A group word (@all, @here,
  // @everyone, @owner) or a selector (@role:…, @trust:…) is none either, except with `groups`
  // a bare @all, which comes with group "all" (a project group chat, routes/events.py
  // resolve(groups=True)). Nothing inside code. Each as { at, end, owner, handle, instance,
  // group }: `at` the @'s UTF-16 index, `end` the mention's. The one scanner of the hints, the
  // @all of a group chat and the fixture hub (js/api.js).
  function candidates(text, groups) {
    const code = codeRanges(text);
    const found = [];
    let c = 0;
    for (let at = text.indexOf("@"); at >= 0; at = text.indexOf("@", at + 1)) {
      if (at > 0 && NOT_BEFORE.test(text[at - 1])) continue;
      const run = stick(RUN, text, at + 1);
      if (!run) continue;
      const runEnd = at + 1 + run[0].length;
      let owner = null;
      let handle = run[0].replace(/-+$/, "");
      let end = at + 1 + handle.length;
      const second = text[runEnd] === "/" ? stick(RUN, text, runEnd + 1) : null;
      if (second && second[0].replace(/-+$/, "")) {
        owner = run[0];
        handle = second[0].replace(/-+$/, "");
        end = runEnd + 1 + handle.length;
      }
      if (!handle) continue;
      let instance = null;
      const suffix = stick(SUFFIX, text, end);
      if (suffix && !NOT_AFTER.test(text[end + suffix[0].length] || "")) {
        instance = suffix[1];
        end += suffix[0].length;
      }
      if (NOT_AFTER.test(text[end] || "")) continue;
      let group = null;
      if (owner === null && (GROUP_WORDS.includes(handle) || ((handle === "role" || handle === "trust") && text[end] === ":"))) {
        if (!(groups && handle === "all" && instance === null)) continue;
        group = "all";
      }
      while (c < code.length && code[c][1] <= at) c += 1;
      if (c < code.length && code[c][0] <= at) continue;
      found.push({ at, end, owner, handle, instance, group });
    }
    return found;
  }
  M.mentionCandidates = (text, groups) => candidates(String(text), !!groups);

  // The mentions of a text for the chats' hints, `groups` as above: a project group chat reads
  // with them on; a project message, which a direct chat's hint offers, and a cross chat
  // (cross_chats.py candidates) with them off. Each as { text, owner, handle, instance, group },
  // `text` as written without its @. A direct chat's hint takes the first, a group or cross
  // chat's the short ones (tsk-vtgb0dxefkrn).
  M.mentionsIn = (value, groups) => candidates(String(value), !!groups).map((x) => ({
    text: (x.owner ? x.owner + "/" : "") + x.handle + (x.instance ? "#" + x.instance : ""),
    owner: x.owner, handle: x.handle, instance: x.instance, group: x.group }));

  // The UTF-16 index of each @all a project group chat takes as its group word (§8.6), in order.
  M.mentionAll = (text) => candidates(String(text), true).filter((x) => x.group).map((x) => x.at);

  // Attaches the picker to a textarea; loadMembers() answers the project's
  // members once, when the first @ is typed. selfId is left out.
  // opts.everyone: a project group chat's field, where @all mentions every
  // participant (§8.6, "@all in a group chat"); the picker offers it there,
  // and nowhere else, after the members that match.
  M.mentionPicker = function (textarea, loadMembers, selfId, opts) {
    const { allowed, onPick, everyone } = opts || {};
    serial += 1;
    const listId = "mention-list-" + serial;
    const list = h("ul", { class: "mention-list", id: listId, role: "listbox", "aria-label": M.t("mentions.list"), hidden: true });
    let members = null;
    let loading = null;
    let shown = [];
    let active = 0;
    textarea.setAttribute("aria-autocomplete", "list");
    // A textarea is a textbox: aria-autocomplete, aria-controls and
    // aria-activedescendant are its; aria-expanded is not (axe aria-allowed-attr).
    textarea.setAttribute("aria-controls", listId);

    const caret = () => (typeof textarea.selectionStart === "number" ? textarea.selectionStart : textarea.value.length);

    function close() {
      shown = [];
      list.hidden = true;
      clear(list);
      textarea.removeAttribute("aria-activedescendant");
    }

    // An option: a member, one of an agent's instances ({m, inst}), or @all ({all: true}).
    function pick(option) {
      const at = caret();
      const before = textarea.value.slice(0, at);
      const typed = TYPED.exec(before);
      if (!typed) { close(); return; }
      const start = at - (typed[0].length - typed[1].length);
      // The long form where the short one is two agents' (§8.6), then the instance's #id.
      const said = option.all ? "all" : M.dom.handleIn(members, option.m) + (option.inst ? "#" + option.inst.id : "");
      textarea.value = textarea.value.slice(0, start) + "@" + said + " " + textarea.value.slice(at);
      const next = start + said.length + 2;
      if (textarea.setSelectionRange) textarea.setSelectionRange(next, next);
      close();
      textarea.focus();
      // The value was set from here, which fires no input: a draft or a hint keeps up through this.
      if (onPick) onPick();
    }

    function draw() {
      clear(list);
      shown.forEach((option, i) => {
        const { m, inst } = option;
        const id = listId + "-" + i;
        const attrs = {
          id,
          role: "option",
          class: "mention-option" + (i === active ? " active" : ""),
          "aria-selected": i === active ? "true" : "false",
          // mousedown, not click: the textarea keeps its focus and caret.
          onmousedown: (e) => { e.preventDefault(); pick(option); },
        };
        if (option.all) {
          append(list, h("li", attrs, h("span", { class: "mention-handle" }, "@all"), " ", h("span", { class: "muted" }, M.t("mentions.all"))));
          return;
        }
        append(list, h("li", attrs, h("span", { class: "mention-handle" }, "@" + M.dom.handleIn(members, m) + (inst ? "#" + inst.id : "")), " ",
        h("span", { class: "muted" }, inst
          ? [m.display_name, inst.dormant ? M.t("mentions.instance.dormant") : M.t("mentions.instance")].join(" · ")
          : m.display_name + (m.kind === "agent" ? " · " + M.t("mentions.agent") : ""))));
      });
      list.hidden = !shown.length;
      if (shown.length) textarea.setAttribute("aria-activedescendant", listId + "-" + active);
      else textarea.removeAttribute("aria-activedescendant");
    }

    // What is typed before the caret, if it is a mention being written.
    function typedNow() {
      const at = caret();
      const before = textarea.value.slice(0, at);
      const typed = TYPED.exec(before);
      return typed && !inCode(textarea.value, at) ? typed : null;
    }

    // Every input, blur and Escape starts a new generation: an answer that
    // comes back for an older one draws nothing.
    let generation = 0;
    async function update() {
      const mine = ++generation;
      if (!typedNow()) { close(); return; }
      if (!members) {
        // A failed read is tried again at the next @, not given up for good.
        loading = loading || Promise.resolve(loadMembers()).then((items) => { members = items; }, () => { loading = null; });
        await loading;
        if (!members) { if (mine === generation) close(); return; }
      }
      if (mine !== generation) return;
      // Read again: the text, the caret or the focus may have moved meanwhile.
      const typed = typedNow();
      const away = document.activeElement && document.activeElement !== textarea;
      if (!typed || away) { close(); return; }
      const q = typed[2];
      const iq = typed[3];
      // With a "/" typed the long form is matched; before it, the handle.
      // Where @all is the group word, a member whose handle is "all" is reached by it, never named (§8.6).
      const matching = members.filter((m) => m.id !== selfId && (!allowed || allowed(m)) && (q.includes("/") ? M.dom.handleIn(members, m).startsWith(q) : m.handle.startsWith(q))
        && !(everyone && M.dom.handleIn(members, m) === "all"));
      // An agent's instances follow it, those not revoked; with a "#" typed only
      // the instances of the agent named in full, by the id typed so far.
      const instancesOf = (m) => (m.kind === "agent" ? (m.instances || []).filter((i) => !i.revoked_at && typeof i.id === "string") : []);
      if (iq === undefined) {
        // @all keeps one slot where it is offered and what is typed starts it.
        const all = everyone && !q.includes("/") && "all".startsWith(q) ? [{ all: true }] : [];
        // The members come first, as many as fit; instances only fill the slots
        // left, each after its agent, so a short @ still shows every member it did.
        const base = matching.slice(0, SHOWN - all.length);
        let room = SHOWN - all.length - base.length;
        shown = [].concat(...base.map((m) => {
          const extra = room > 0 ? instancesOf(m).slice(0, room) : [];
          room -= extra.length;
          return [{ m }].concat(extra.map((inst) => ({ m, inst })));
        })).concat(all);
      } else {
        shown = [].concat(...matching.filter((m) => M.dom.handleIn(members, m) === q || m.handle === q)
          .map((m) => instancesOf(m).filter((i) => i.id.startsWith(iq)).map((inst) => ({ m, inst })))).slice(0, SHOWN);
      }
      active = 0;
      draw();
    }

    textarea.addEventListener("input", update);
    textarea.addEventListener("blur", () => { generation += 1; close(); });
    textarea.addEventListener("keydown", (e) => {
      if (!shown.length) return;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        active = (active + (e.key === "ArrowDown" ? 1 : shown.length - 1)) % shown.length;
        draw();
      } else if (e.key === "Enter" || e.key === "Tab") {
        if (e.ctrlKey || e.metaKey) {
          // Ctrl+Enter sends and does not pick. Not prevented, so that it still sends; the list
          // closes, as it would stand over the emptied field and swallow the next Enter.
          generation += 1;
          close();
          return;
        }
        e.preventDefault();
        pick(shown[active]);
      } else if (e.key === "Escape") {
        e.preventDefault();
        generation += 1;
        close();
      }
    });
    return list;
  };

  // The picker on a field of a project, offering its members (§8.6).
  M.projectMentionPicker = function (ctx, textarea, opts) {
    return M.mentionPicker(textarea, () => M.api.getAll(ctx.base + "/members").then((r) => r.items), ctx.me.id, opts);
  };
})(window.Maity);
