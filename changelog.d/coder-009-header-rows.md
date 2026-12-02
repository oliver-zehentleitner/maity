### Fixed

- web: a project's head keeps its views (Inbox to Settings) on one line at the bottom. While
  they fit beside the project's links and state (Repository to Why, Build, Released), those
  stand at their right as before; once they do not, at a narrow desktop width or on a phone,
  the links and state move to a line of their own above the views. The row of tabs, the links
  and the views never wrap: each stays one line and scrolls sideways, and a link or view
  reached with the keyboard, and the current view on load, are scrolled into sight. Before,
  the links squeezed the views to three on a narrow desktop and wrapped to two lines on a phone.
