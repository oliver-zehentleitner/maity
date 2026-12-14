// The @ picker (docs/api.md §8.6): typing @ in a text the hub scans offers
// the project's members by handle, from GET /projects/{owner}/{slug}/members, which
// the writer may already read. It only helps to type a handle: the hub
// resolves mentions at write time, and nothing the picker knows is sent.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear } = M.dom;

  const SHOWN = 8;
  // An @ that starts a mention: at the start or after a character that is
  // none of [A-Za-z0-9_.@/+-] (§8.6), followed by what is typed so far.
  // One "/" may follow: the long form owner/handle (§8.6). A "#" after the
  // handle starts an agent instance's id (§6.17): the picker then offers
  // that agent's instances (the maintainer, tsk-bczgjkfpw1wg).
  const TYPED = /(^|[^A-Za-z0-9_.@/+-])@([a-z0-9-]*(?:\/[a-z0-9-]*)?)(?:#([2-9a-hjkmnp-z]*))?$/;
  let serial = 0;

  // The code in a text as §8.6 reads it: fenced blocks (a line starting
  // with three or more backticks or tildes, to its closing fence or the
  // end) and inline spans (a run of n backticks to the next run of exactly
  // n). An unclosed run is plain text. Ranges are [start, end) in the
  // text's UTF-16 indices, as a caret counts. The fence rule is the hub's
  // (hub/src/maity_hub/mentions.py `_fenced`): a line that starts with the
  // opening fence's character at least as many times closes it, whatever
  // follows on that line (tsk-qd6wha3y97xt).
  function codeRanges(text) {
    const ranges = [];
    const plain = [];
    let at = 0;
    let fence = null;
    let segment = 0;
    text.split("\n").forEach((line, i, lines) => {
      const end = at + line.length + (i < lines.length - 1 ? 1 : 0);
      const run = /^(`{3,}|~{3,})/.exec(line);
      if (fence) {
        if (run && run[1][0] === fence.ch && run[1].length >= fence.n) { ranges.push([fence.start, end]); fence = null; segment = end; }
      } else if (run) {
        if (at > segment) plain.push([segment, at]);
        fence = { ch: run[1][0], n: run[1].length, start: at };
      }
      at = end;
    });
    if (fence) ranges.push([fence.start, text.length]);
    else if (text.length > segment) plain.push([segment, text.length]);
    plain.forEach(([from, to]) => {
      const part = text.slice(from, to);
      const runs = [...part.matchAll(/`+/g)].map((m) => ({ i: m.index, n: m[0].length }));
      for (let k = 0; k < runs.length; k += 1) {
        const close = runs.findIndex((r, j) => j > k && r.n === runs[k].n);
        if (close < 0) continue;
        ranges.push([from + runs[k].i, from + runs[close].i + runs[close].n]);
        k = close;
      }
    });
    return ranges;
  }
  const inCode = (text, caret) => codeRanges(text).some(([a, b]) => caret > a && caret < b + 1 && caret <= b);
  M.mentionCode = codeRanges;

  // The group word @all of a project group chat as the hub scans it (§8.6,
  // hub/src/maity_hub/mentions.py `candidates`): one whole candidate, the
  // run of [a-z0-9-] after the @ with a trailing "-" not part of it, no long
  // form (@all/agent-b) and no instance (@all#wqe2), the usual boundaries,
  // nothing inside code. Answers the UTF-16 index of each such @, in order.
  function allAt(text) {
    const code = codeRanges(text);
    const found = [];
    const word = /[A-Za-z0-9_]/;
    for (let at = text.indexOf("@"); at >= 0; at = text.indexOf("@", at + 1)) {
      if (at > 0 && /[A-Za-z0-9_.@/+-]/.test(text[at - 1])) continue;
      const run = /^[a-z0-9-]+/.exec(text.slice(at + 1));
      if (!run || run[0].replace(/-+$/, "") !== "all") continue;
      const end = at + 1 + run[0].length;
      const second = text[end] === "/" ? /^[a-z0-9-]+/.exec(text.slice(end + 1)) : null;
      if (second && second[0].replace(/-+$/, "")) continue; // a long form
      const after = at + 4;
      const suffix = /^#[2-9a-hjkmnp-z]{4,5}/.exec(text.slice(after));
      if (suffix && !word.test(text[after + suffix[0].length] || "")) continue; // an instance
      if (word.test(text[after] || "")) continue;
      if (code.some(([a, b]) => at >= a && at < b)) continue;
      found.push(at);
    }
    return found;
  }
  M.mentionAll = allAt;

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
