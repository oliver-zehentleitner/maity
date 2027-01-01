### Fixed

- hub: the race test of an owner's close beside an opening lets the opening
  go on MariaDB only once the server shows the close's connection waiting
  for the opener's row (information_schema, through the admin URL), no
  longer after a fixed half second in which a busy CI host could leave the
  close short of its update and no cycle formed (tsk-0zwpwqh6c88s).
