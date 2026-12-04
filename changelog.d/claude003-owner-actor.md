### Changed

- hub: the events an owner who holds no membership in the project writes on the line's owner
  routes and the cross-owner consent request they file, in the chat and its verdicts, on
  placements, by a runner's direct attach and its detach (`runner_attached`,
  `runner_detached`), by a bridge's end and by the agent profile's delete now name them
  through one builder, which carries the call's session and credential as a member's actor
  does; those routes no longer leave them out. Not every such event goes through it yet: a
  message in a cross-project chat and an invitation's accept still build the human who is no
  member directly and are out of scope here. A browser call carries neither today, so no
  stored event reads differently.
