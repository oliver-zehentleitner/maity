### Fixed

- web: removing an uploaded picture no longer makes the page ask the hub for the removed
  picture. From the moment Remove is pressed, a copy of it still waiting to come into view
  or still loading (the 64 px picture on Profile, the header's) keeps the generated picture
  instead of reading the old address, which answers 404 once the upload is gone; if the hub
  refuses the removal, the picture loads again (tsk-rgbnqxkc1xem).
