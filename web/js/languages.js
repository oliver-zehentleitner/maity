// The languages the dashboard offers and shows: the hub's list, the picker of the interface language,
// a language's own name, and the picker of the personal language (docs/api.md §6.2). Split from
// js/notify-settings.js (tsk-eed6xxgbssxn); the pickers are drawn on the login and registration
// pages, the account's Settings, a project's Settings and the member view, always while a view is drawn, so this
// file loads right after notify-settings.js without any other order to keep.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append } = M.dom;

  // The hub's list (§6.2), read once a page; null if it can't be had, and then the next call tries again.
  let languages = null;
  const loadLanguages = () => {
    languages = languages || M.api.get("/languages")
      .then((answer) => (Array.isArray(answer.items) ? answer.items : null))
      .catch(() => null)
      .then((items) => { if (!items) languages = null; return items; });
    return languages;
  };

  M.languages = loadLanguages;

  // The languages the dashboard has, each by its own name; null while there is only one.
  // withBrowser adds the choice of no language of one's own, value "".
  M.interfacePicker = (id, current, withBrowser) => {
    if (M.i18n.available.length < 2) return null;
    const select = h("select", { id },
      withBrowser ? h("option", { value: "" }, M.t("language.interface.browser")) : null,
      // A value chosen where no catalog is here yet stays shown, or saving would clear it.
      [...M.i18n.available, ...(current && !M.i18n.available.includes(current) ? [current] : [])]
        .map((tag) => h("option", { value: tag }, M.languageName(tag))));
    select.value = current;
    return select;
  };

  // A language's own name from the browser, the tag if it has none: until the hub's list is here.
  M.languageName = (tag) => {
    try { return new Intl.DisplayNames([tag], { type: "language" }).of(tag) || tag; } catch { return tag; }
  };

  // Writes a language's own name, and again with the hub's when that differs: ICU has none for
  // some languages and answers in English, and the display should say what the picker says.
  M.writeLanguageName = (tag, write) => {
    const first = M.languageName(tag);
    write(first);
    loadLanguages().then((items) => {
      const listed = items && items.find((l) => l.tag === tag);
      if (listed && listed.name !== first) write(listed.name);
    });
  };

  // The languages the hub offers a person (`common`, §6.2), each by its own name, and one already
  // chosen outside them, with a field that narrows them:
  // by that name, the tag or the English name, so someone can find a script they can't type.
  M.languagePicker = (id, current) => {
    const select = h("select", { id });
    const search = h("input", { type: "search", class: "language-search", "aria-label": M.t("notify.language.search"), placeholder: M.t("notify.language.search") });
    let all = [{ tag: "en", name: "English" }, { tag: "de", name: "Deutsch" }];
    let chosen = current;
    const english = (tag) => { try { return new Intl.DisplayNames(["en"], { type: "language" }).of(tag) || ""; } catch { return ""; } };
    const fill = () => {
      const needle = search.value.trim().toLowerCase();
      const match = (l) => !needle || l.tag === chosen || [l.name, l.tag, english(l.tag)].some((text) => text.toLowerCase().includes(needle));
      const known = all.some((l) => l.tag === chosen) ? all : [...all, { tag: chosen, name: M.languageName(chosen) }];
      select.textContent = "";
      append(select, known.filter(match).map((l) => h("option", { value: l.tag }, l.name)));
      select.value = chosen;
    };
    select.addEventListener("change", () => { chosen = select.value; });
    search.addEventListener("input", fill);
    fill();
    loadLanguages().then((items) => { if (items) { all = items.filter((l) => l.common); fill(); } });  // else the two stay
    return { select, search, set: (tag) => { chosen = tag; fill(); } };
  };
})(window.Maity);
