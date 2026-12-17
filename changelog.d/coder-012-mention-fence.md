### Fixed

- web: the @ picker reads a code fence as the hub does. A line that starts
  with the opening fence's character (backtick or tilde) at least as many
  times closes the fence, whatever follows on that line, so after a closing
  line such as `~~~ then` the picker offers members again where the hub
  reads mentions. Before, such a line left the rest of the text as code to
  the picker, and it offered nothing there.
