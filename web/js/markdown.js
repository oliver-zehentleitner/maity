// Markdown as DOM nodes, for what humans and agents write in a chat: the
// small part of CommonMark people use there — paragraphs and line breaks,
// headings, lists, quotes, fenced code (with a Copy button), pipe tables,
// inline code, emphasis, and links that are plain https. Every piece of text becomes a
// text node: raw HTML stays visible as text, and no markup is parsed
// (context/rendering.md). What is not understood is shown as written. Ids
// in the text outside code become links (js/ids.js) where the caller says
// which project the text belongs to; the mentions the hub stored for the
// text (§8.6) become member links outside code. One renderer for chats,
// requests, project messages, cards and notes (the maintainer, 2026-10-31).
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, safeUrl } = M.dom;

  // The text being drawn: its mentions, marked in the source as private-use
  // placeholders (\uE000<n>\uE001) that no other rule reads, each drawn as a
  // member link in text and restored to what was written inside code.
  const MARK = /\uE000(\d+)\uE001/g;
  let marks = [];
  const restore = (s) => String(s).replace(MARK, (all, n) => (marks[n] ? marks[n].said : ""));
  // `out.push(...items)` passes every item as an argument, and a long line's
  // thousands of nodes overflow the call stack; this appends them one by one.
  const append = (out, items) => { for (const item of items) out.push(item); return out; };

  function withMarks(s, plain) {
    const out = [];
    let from = 0;
    for (const m of s.matchAll(MARK)) {
      if (m.index > from) append(out, plain(s.slice(from, m.index)));
      const x = marks[m[1]];
      // @handle#id: the handle and the #id are two links side by side (tsk-bczgjkfpw1wg).
      if (x && x.href && x.instanceHref) {
        const cut = x.said.length - x.instance.length - 1;
        out.push(h("a", { class: "mention", href: x.href }, x.said.slice(0, cut)),
          h("a", { class: "mention mention-instance", href: x.instanceHref, title: x.title }, x.said.slice(cut)));
      } else if (x) out.push(x.href ? h("a", { class: "mention", href: x.href, title: x.title }, x.said) : h("span", { class: "mention", title: x.title }, x.said));
      from = m.index + m[0].length;
    }
    if (from < s.length) append(out, plain(s.slice(from)));
    return out;
  }

  // The clipboard, and what is said after it: "Copied", or how to copy by hand.
  // Through the one clipboard helper (M.dom.copy); inline code says it beside itself, a block on its button.
  async function copied(text) {
    return (await M.dom.copy(text)) ? M.t("md.copy_failed") : M.t("md.copied");
  }

  // Inline code copies itself on a click, or Enter or Space (the maintainer,
  // tsk-rdx6gaqveygx); a click that ends a selection inside it copies nothing.
  // "Copied" stands beside it for two seconds, a status for a screen reader.
  function inlineCode(written) {
    const text = restore(written);
    const said = h("span", { class: "md-copied", role: "status" });
    const copy = async () => {
      said.textContent = await copied(text);
      window.setTimeout(() => { said.textContent = ""; }, 2000);
    };
    // Only a click that ends a selection inside this code is a selection,
    // not a copy; one elsewhere on the page never swallows a key.
    const selectedHere = () => {
      const sel = window.getSelection ? window.getSelection() : null;
      return !!sel && !sel.isCollapsed && String(sel) !== "" && typeof sel.containsNode === "function" && sel.containsNode(code, true);
    };
    const code = h("code", { class: "md-inline-copy", tabindex: "0", role: "button", title: M.t("md.click_to_copy"), "aria-label": M.t("md.copy.label", { what: text }),
      onclick: () => { if (!selectedHere()) copy(); },
      onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); copy(); } } }, text);
    return [code, said];
  }

  // Inline: code spans first (a run of n backticks to the next run of
  // exactly n), then links, autolinks and emphasis in the text between.
  // Each run's closing run is found from the end, once for the line: a
  // search from the start for every run grew with the square of the runs.
  function inline(text, at) {
    const out = [];
    let from = 0;
    const runs = [...text.matchAll(/`+/g)];
    const next = new Array(runs.length).fill(-1);
    const seen = new Map();
    for (let k = runs.length - 1; k >= 0; k -= 1) {
      const length = runs[k][0].length;
      if (seen.has(length)) next[k] = seen.get(length);
      seen.set(length, k);
    }
    for (let k = 0; k < runs.length; k += 1) {
      const open = runs[k];
      const close = next[k];
      if (close < 0) continue;
      append(out, spans(text.slice(from, open.index), at));
      const inner = text.slice(open.index + open[0].length, runs[close].index);
      const code = inner.length > 2 && inner.startsWith(" ") && inner.endsWith(" ") ? inner.slice(1, -1) : inner;
      const linked = at && M.ids.only(restore(code), at);
      if (linked) out.push(linked);
      else append(out, inlineCode(code));
      from = runs[close].index + runs[close][0].length;
      k = close;
    }
    append(out, spans(text.slice(from), at));
    return out;
  }

  // [text](https://…), a bare https://… and **strong**, *em* or _em_.
  // A path as a link target was the dashboard's landing page's alone; the
  // hub renders that page now (§16.7), so here it stays text. A link's
  // target holds no `[`, as in the hub's renderer (§16.7): what one `[`
  // reads ends at the next, where a target to the line's end was read
  // again from every `[`.
  const TOKEN = /\[([^\[\]\n]+)\]\((https:\/\/[^\s)\[]+)\)|(https:\/\/[^\s<>()]+[^\s<>().,;:!?'"])|\*\*([^*\n]+)\*\*|(?:^|(?<=[\s(]))[*_]([^*_\n]+)[*_](?=$|[\s).,;:!?])/g;
  function spans(text, where) {
    const out = [];
    const plain = (s) => withMarks(s, (t) => (where ? M.ids.link(t, where) : [t]));
    let at = 0;
    for (const m of text.matchAll(TOKEN)) {
      if (m.index > at) append(out, plain(text.slice(at, m.index)));
      if (m[1] !== undefined) {
        // A mention the hub stored inside a link (a label, an address's query) is the link's
        // text as written, never a placeholder and never a member link.
        const label = restore(m[1]), target = restore(m[2]);
        const url = safeUrl(target);
        // A text that looks like another address says where the link goes.
        const looks = /^\s*(https?:\/\/|www\.)/i.test(label) && hostOf(label) !== hostOf(target);
        // An https link opens apart, without an opener.
        out.push(!url ? restore(m[0]) : h("a", { href: url, rel: "noopener noreferrer", target: "_blank" }, label));
        if (url && looks) out.push(h("span", { class: "md-real-href" }, " ", M.t("md.goes_to", { host: hostOf(target) })));
      } else if (m[3] !== undefined) {
        const written = restore(m[3]);
        const url = safeUrl(written);
        out.push(url ? h("a", { href: url, rel: "noopener noreferrer", target: "_blank" }, written) : restore(m[0]));
      } else if (m[4] !== undefined) {
        out.push(h("strong", null, plain(m[4])));
      } else {
        out.push(h("em", null, plain(m[5])));
      }
      at = m.index + m[0].length;
    }
    if (at < text.length) append(out, plain(text.slice(at)));
    return out;
  }

  const hostOf = (u) => (/^\s*(?:https?:\/\/)?([^/?#\s]+)/i.exec(u) || [null, ""])[1].toLowerCase();

  // A paragraph's lines, each break kept.
  function lines(list, at) {
    const out = [];
    list.forEach((l, i) => { if (i) out.push(h("br")); append(out, inline(l, at)); });
    return out;
  }

  // Characters that make code read differently from what runs (Trojan Source).
  const INVISIBLE = /[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]/;
  let blocks = 0;
  function codeBlock(written, lang) {
    const code = restore(written);
    blocks += 1;
    const name = lang ? M.t("md.block.lang", { lang, n: blocks }) : M.t("md.block", { n: blocks });
    const pre = h("pre", { class: "md-code", tabindex: "0", role: "region", "aria-label": name }, h("code", null, code));
    const copy = h("button", {
      type: "button",
      class: "small md-copy",
      "aria-label": M.t("md.copy.label", { what: name }),
      onclick: async () => {
        copy.textContent = await copied(code);
        window.setTimeout(() => { copy.textContent = M.t("md.copy"); }, 2000);
      },
    }, M.t("md.copy"));
    // The language and Copy sit inside the block's corner (the designer's
    // pass part 1); a warning about invisible characters stands above it.
    return h("div", { class: "md-code-box" },
      INVISIBLE.test(code) ? h("p", { class: "flag md-invisible" }, M.t("md.invisible")) : null,
      h("div", { class: "md-code-frame" },
        h("div", { class: "md-code-bar" }, lang ? h("span", { class: "md-lang" }, lang) : null, copy),
        pre));
  }

  // Quotes nest at most this deep; deeper is shown as written.
  const MAX_DEPTH = 8;

  // A list item: its indent, its marker, its text.
  const ITEM = /^([ \t]*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
  const indentOf = (s) => s.replace(/\t/g, "    ").length;

  // A list from line `i`, and the line after it. An item indented further
  // than the list's first opens a list inside the item before it, of
  // either kind; one indented no further than the list around this one
  // ends it, as does an item of the other kind not indented further. In
  // between it is one more item here, as in CommonMark. Lists nest at most
  // MAX_DEPTH deep; deeper items stay in the deepest list.
  function list(all, i, at, level, outer) {
    const head = ITEM.exec(all[i]);
    const base = indentOf(head[1]);
    const ordered = /\d/.test(head[2]);
    const items = [];
    while (i < all.length) {
      const m = ITEM.exec(all[i]);
      if (!m) break;
      const indent = indentOf(m[1]);
      if (indent <= outer) break;
      if (indent > base && items.length && level + 1 < MAX_DEPTH) {
        const [inner, next] = list(all, i, at, level + 1, base);
        items[items.length - 1].push(inner);
        i = next;
        continue;
      }
      if (indent <= base && /\d/.test(m[2]) !== ordered) break;
      items.push(inline(m[3], at));
      i += 1;
    }
    // A numbered list starts where its first item does.
    const first = ordered ? parseInt(head[2], 10) : 1;
    return [h(ordered ? "ol" : "ul", ordered && first !== 1 ? { start: String(first) } : null, items.map((x) => h("li", null, x))), i];
  }

  // Blocks, line by line. `at`: the project the text belongs to
  // ({slug, repository}, M.ids.where), for its ids as links; none, none.
  // `opts`: {mentions, field, hrefOf, ctx}, the hub's stored mentions of the
  // text (§8.6), the field they are for ("body" by default), the member's
  // address (none: shown, not linked) and the members it knows for aliases.
  // `opts.anchors`: a Map from a 1-based line of the source to {level,
  // anchor}, the headings a page of its own gives an `id` (the whole
  // contract, §6.8): that line is drawn as a real heading of its level,
  // whatever its own marks say, so the ids are the hub's and never this
  // renderer's guess. Only at the top level, where a line is the file's.
  // `opts.tables`: false draws a table's lines as text, as the hub's own
  // pages draw them (the visitor views, docs/api.md §16.9).
  M.markdown = function (source, at, opts) {
    const o = opts || {};
    const text = String(source || "");
    // A text that already holds the placeholders' characters is drawn without mention links.
    const spans = /[\uE000\uE001]/.test(text) ? [] : M.dom.mentionSpans(text, o.mentions, o.field || "body", o.ctx);
    const chars = Array.from(text);
    let marked = "";
    let from = 0;
    marks = spans.map((x, n) => {
      marked += chars.slice(from, x.offset).join("") + "\uE000" + n + "\uE001";
      from = x.offset + x.length;
      // @all (§8.6) is highlighted as a mention and links to no member.
      if (x.group) return { said: x.said, href: null, instance: null, instanceHref: null, title: M.t("mentions.all") };
      const href = o.hrefOf ? o.hrefOf(x.member_id) : null;
      // The instance's own link where the member's is one and the text says its #id.
      const instanceHref = href && x.instance && o.ctx && typeof o.ctx.link === "function" && x.said.endsWith("#" + x.instance)
        ? M.dom.instanceHref(o.ctx, x.member_id, x.instance) : null;
      return { said: x.said, href, instance: x.instance, instanceHref, title: x.instance ? M.t("member.instance", { id: x.instance }) : null };
    });
    marked += chars.slice(from).join("");
    try { return render(marked, at, 0, o.anchors, o.tables !== false); } finally { marks = []; }
  };
  // An ATX heading's text as the hub reads it (§6.8): up to three spaces,
  // the marks, the title, a closing run of marks dropped; null for a line
  // that is no heading. String steps, one pass over the line each, so the
  // work grows with the line's length: the patterns they replace tried every
  // start in a run of spaces. A line separator after the marks makes no
  // heading, as the pattern's `.` held none.
  const blank = (c) => c === " " || c === "\t";
  function atxTitle(line) {
    let start = 0;
    while (start < 3 && line[start] === " ") start += 1;
    let level = 0;
    while (line[start + level] === "#") level += 1;
    const rest = line.slice(start + level);
    if (level < 1 || level > 6 || (rest && !blank(rest[0])) || /[\u2028\u2029]/.test(rest)) return null;
    let from = 0;
    let to = rest.length;
    while (from < to && blank(rest[from])) from += 1;
    while (to > from && blank(rest[to - 1])) to -= 1;
    let end = to;
    while (end > from && rest[end - 1] === "#") end -= 1;
    if (end < to && end > from && blank(rest[end - 1])) to = end; // a closing sequence
    return rest.slice(from, to).trim();
  }
  // Its section number, as the hub finds one, is a text of its own.
  const NUMBER = /^\d+(?:\.\d+)*\.?$/;
  function anchored(line, where, at) {
    const atx = atxTitle(line);
    const title = atx === null ? line.trim() : atx;
    const cut = title.indexOf(" ");
    const first = cut < 0 ? title : title.slice(0, cut);
    const numbered = NUMBER.test(first) && cut > 0;
    return h("h" + where.level, { id: where.anchor, class: "md-anchored" },
      numbered ? [h("span", { class: "md-number" }, first), " ", inline(title.slice(cut + 1).trim(), at)] : inline(title, at));
  }

  // A fence (§8.6: three or more backticks or tildes, up to three spaces
  // in); a backtick fence's info string has no backtick; its first word
  // is the language.
  function fenceOf(line) {
    const fence = /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(line);
    return fence && !(fence[1][0] === "`" && fence[2].includes("`")) ? fence : null;
  }
  const HEADING = /^(#{1,3})\s+(.*)$/;

  // Pipe tables, as GitHub draws them (the owner, tsk-8bv5q0nb726c). At
  // most this many columns and body rows: padding short rows to the header
  // makes columns × rows cells, and a browser lays out every cell of a
  // table before it draws one. A table above either is text, all of it.
  const MAX_COLUMNS = 32;
  const MAX_ROWS = 1000;
  // A run of spaces and tabs off both ends, by steps, as atxTitle does.
  function trimmed(s) {
    let from = 0;
    let to = s.length;
    while (from < to && blank(s[from])) from += 1;
    while (to > from && blank(s[to - 1])) to -= 1;
    return s.slice(from, to);
  }
  // A row's cells, in one pass over the line: `\|` is a pipe in the cell,
  // any other `|` ends one, also inside code, as on GitHub; one at the
  // line's start or end only opens or closes the row. Null for a line
  // without such a pipe, which is no row.
  function cells(line) {
    const row = trimmed(line);
    const out = [];
    let cell = "";
    let from = 0;
    let last = -1;
    for (let k = 0; k < row.length; k += 1) {
      if (row[k] === "\\" && row[k + 1] === "|") {
        cell += row.slice(from, k) + "|";
        k += 1;
        from = k + 1;
      } else if (row[k] === "|") {
        out.push(cell + row.slice(from, k));
        cell = "";
        from = k + 1;
        last = k;
      }
    }
    if (last < 0) return null;
    out.push(cell + row.slice(from));
    if (row[0] === "|") out.shift();
    if (last === row.length - 1 && out.length) out.pop();
    return out.map(trimmed);
  }
  // A delimiter row's alignments (left, center, right or null), one per
  // column, however many; null for a line that is no delimiter row.
  const DELIMITER = /^:?-+:?$/;
  function alignments(line) {
    const row = cells(line);
    if (!row || !row.length) return null;
    const out = [];
    for (const c of row) {
      if (!DELIMITER.test(c)) return null;
      const left = c[0] === ":";
      const right = c[c.length - 1] === ":";
      out.push(left && right ? "center" : right ? "right" : left ? "left" : null);
    }
    return out;
  }
  // A line that opens a block of its own, and so is no row of a table.
  const opensBlock = (line, n, anchors, level) => !line.trim() || !!fenceOf(line) || !!(anchors && level === 0 && anchors.get(n))
    || HEADING.test(line) || /^>\s?/.test(line) || ITEM.test(line);
  let tables = 0;
  // A table from line `i`: its header row, its delimiter row (as many
  // cells), and the rows after them up to a line without a pipe or one
  // that opens a block of its own. Not GitHub's rule, where such a line is
  // a row of one cell: a sentence right under a table stays a sentence.
  // Null where line `i` opens no table; [node, next] for a table, or
  // [null, next] above either cap (too many columns or too many rows), its
  // lines then all text at once up to where the table would end, never
  // read again from the line after the header, so no smaller table is
  // found inside it. Each line is split at most three times, so the work
  // grows with the text's length.
  function table(all, i, at, anchors, level) {
    const next = all[i + 1];
    if (next === undefined || !all[i].includes("|") || !next.includes("|") || !next.includes("-") || opensBlock(next, i + 2, anchors, level)) return null;
    const align = alignments(next);
    const head = align && cells(all[i]);
    if (!head || head.length !== align.length) return null;
    const wide = align.length > MAX_COLUMNS;
    const rows = [];
    let k = i + 2;
    for (; k < all.length && !opensBlock(all[k], k + 1, anchors, level); k += 1) {
      const row = cells(all[k]);
      if (!row) break;
      if (!wide && rows.length <= MAX_ROWS) rows.push(row);
    }
    if (wide || rows.length > MAX_ROWS) return [null, k];
    // Short rows are filled with empty cells, the extra cells of long ones dropped, as on GitHub.
    const cell = (tag, text, n) => h(tag, { class: align[n] ? "md-align-" + align[n] : null, scope: tag === "th" ? "col" : null }, inline(text || "", at));
    tables += 1;
    // A wide table scrolls in its box, which a keyboard reaches and a screen reader names, as a code block.
    return [h("div", { class: "md-table-wrap", tabindex: "0", role: "region", "aria-label": M.t("md.table", { n: tables }) },
      h("table", { class: "md-table" },
        h("thead", null, h("tr", null, head.map((x, n) => cell("th", x, n)))),
        rows.length ? h("tbody", null, rows.map((r) => h("tr", null, align.map((_, n) => cell("td", r[n], n))))) : null)), k];
  }

  function render(source, at, depth, anchors, tabled) {
    const level = depth || 0;
    const all = String(source || "").replace(/\r\n?/g, "\n").split("\n");
    const out = [];
    let i = 0;
    let para = [];
    const flush = () => { if (para.length) out.push(h("p", null, lines(para, at))); para = []; };
    while (i < all.length) {
      const line = all[i];
      const fence = fenceOf(line);
      if (fence) {
        flush();
        const lang = (restore(fence[2]).trim().split(/\s+/)[0] || "").slice(0, 40);
        const close = new RegExp("^ {0,3}" + (fence[1][0] === "`" ? "`" : "~") + "{" + fence[1].length + ",}\\s*$");
        const body = [];
        i += 1;
        while (i < all.length && !close.test(all[i])) { body.push(all[i]); i += 1; }
        out.push(codeBlock(body.join("\n"), lang));
        i += 1;
        continue;
      }
      const where = anchors && level === 0 ? anchors.get(i + 1) : null;
      if (where) {
        flush();
        out.push(anchored(line, where, at));
        i += 1;
        continue;
      }
      const heading = HEADING.exec(line);
      if (heading) {
        flush();
        // A heading inside a message is a line of strong text, not a page heading.
        out.push(h("p", { class: "md-h md-h" + heading[1].length }, h("strong", null, inline(heading[2], at))));
        i += 1;
        continue;
      }
      if (/^>\s?/.test(line)) {
        flush();
        const quoted = [];
        while (i < all.length && /^>\s?/.test(all[i])) { quoted.push(all[i].replace(/^>\s?/, "")); i += 1; }
        out.push(level < MAX_DEPTH
          ? h("blockquote", null, render(quoted.join("\n"), at, level + 1, null, tabled))
          : h("p", { class: "md-deep" }, lines(quoted, at)));
        continue;
      }
      if (ITEM.test(line)) {
        flush();
        const [node, next] = list(all, i, at, 0, -1);
        out.push(node);
        i = next;
        continue;
      }
      // A table may follow a paragraph's line directly, as on GitHub; above
      // its caps, every line it read stays a paragraph's.
      const found = tabled ? table(all, i, at, anchors, level) : null;
      if (found) {
        const [node, next] = found;
        if (node) { flush(); out.push(node); } else append(para, all.slice(i, next));
        i = next;
        continue;
      }
      if (!line.trim()) { flush(); i += 1; continue; }
      para.push(line);
      i += 1;
    }
    flush();
    return out;
  }
})(window.Maity);
