### Fixed

- deploy: the chart renders with `secretKey.old` set to null (`--set secretKey.old=null`), as the
  end of a key rotation may leave it, instead of failing on a nil pointer; README step 5 of
  "Rotating the instance key" names the forms that remove the old key.
