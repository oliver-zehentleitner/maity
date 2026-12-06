### Changed

- web e2e (test only): the browser test counts an element's rendered lines and reads its height
  through one helper, `web/tools/e2e_measure.py`: lines from the client rects of a Range over the
  element's text (`Range.getClientRects`), grouped by line, and the height in CSS px, each
  measurement naming its method and the viewport (width, height, devicePixelRatio). The Revoke
  label, the request id in the Card row and in a chat bubble, the product line on a phone and the
  handle hints (until now height over line-height) measure with it, with their thresholds unchanged;
  a new round, `measure_lines_round`, tests the helper on one line, two lines and a wrapped inline
  element, and `make -C web check` fails when `e2e.py` counts lines with height over line-height or
  a Range's rects of its own.
