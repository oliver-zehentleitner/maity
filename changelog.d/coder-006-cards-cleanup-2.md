### Changed

- hub: internal clean-up with no change in behaviour (tsk-92tjmmcfvwm4): a card's dependency
  graph is checked once per write, over the whole resulting graph, and the edge write after it
  only writes; the slower second walk is gone. One helper sets `ships_with` and `related`, one
  reads the cards a card depends on (for the done gate and a release's shipped cards), and the
  takeover module builds its rows, outcomes and due conditions in one place each. The test that
  no module keeps its own copy of the closed statuses compares file and line text, not line
  numbers.
