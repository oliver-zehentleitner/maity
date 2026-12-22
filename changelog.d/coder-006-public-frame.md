### Fixed

- hub: a legal page and its preview list their languages (the `hreflang` links and the footer's
  language switch) in a fixed order, the default language first and the rest alphabetically,
  as the landing page does (tsk-phjz93fq73zn); they followed the order the database kept the
  stored languages in, so on PostgreSQL German came before English.
