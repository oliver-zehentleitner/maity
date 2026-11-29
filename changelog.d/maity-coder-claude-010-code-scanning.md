### Security

- ci: a test holds every checkout of the MariaDB workflow to a commit of main (the event's own commit,
  or a hand start's sha after its check against main), so a change that would let it run other code
  fails in CI.
