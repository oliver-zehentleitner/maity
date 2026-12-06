### Fixed

- web: removing an uploaded picture no longer makes the page ask the hub for the removed
  picture. From the moment Remove is pressed, a copy of it still waiting to come into view
  or still loading (the 64 px picture on Profile, the header's) keeps the generated picture
  instead of reading the old address, which answers 404 once the upload is gone. If the hub
  refuses the removal, those same places load the picture again; one's own picture stored
  again elsewhere (the same image from another tab or the CLI) shows at the page's next
  drawing. A picture editor makes one change at a time (Upload, Remove and an agent's motif
  Save are disabled while one is out), and an answer older than a removal made since does
  not bring the removed picture back (tsk-rgbnqxkc1xem).
