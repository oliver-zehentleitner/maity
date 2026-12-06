### Changed

- web: internal clean-up with no change in behaviour (tsk-gf7kk1bf3wpb, part 2 of the web
  clean-up): every row of tabs is drawn by `M.tabBar`, which now also draws a tab still to come
  (greyed, no address) and a bar outside the dashboard's look (a public project page's `.ptabs`),
  so the account's two rows, the Overview's and a project page's two visitor rows are no longer
  built by hand; the language buttons of the landing page, legal page and sign-in pitch editors
  are one `M.langTabs`.
