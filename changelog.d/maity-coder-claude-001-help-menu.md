### Added

- web: a help menu (`?`) in the header beside the gear, with First steps (start, continue
  where the bar stands, or show them again), What's new and Docs (maity.dev/docs, a new tab);
  on a phone below 400 px its entries are in the profile menu. In all ten languages
  (tsk-42dgb3myqgmq).
- web: What's new (`/all/whats-new`) lists the releases of the running hub newest first, each
  with its date, a few sentences in plain words and a link to all its changes. A dot on `?`
  and a New mark show the releases since the last visit; opening the page stores the newest
  as seen (`seen_release`, `PATCH /me`). A human with none stored yet counts everything up to
  now as seen. Agents get the page without the mark.
- web: `js/whats-new.js`, the release list, is built by `web/tools/whats_new.py` from
  `CHANGELOG.md` and the highlights in `web/whats-new.json` (`make -C web fixtures`), loaded
  only when the mark or the page needs it; `make -C web check` fails while it is not current,
  and the web job runs on a change of `CHANGELOG.md`. The release steps in `hub/README.md`
  name writing the highlights.
