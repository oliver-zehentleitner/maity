### Security

- ci: a test holds the MariaDB workflow's `actions/checkout` steps: the decide job's first checkout of the candidate
  (the event's own commit, or a hand start's sha, which decide's script then refuses unless it is on main), and the
  suites' and every other job's checkout of the commit decide validated. It runs decide's script on a commit of main and
  one outside it, so a change that lets the suites run other code fails in CI. Checkouts made another way than an
  `actions/checkout` step are not covered.
