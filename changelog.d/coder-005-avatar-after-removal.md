### Fixed

- web, e2e: the picture step brings the account's own picture into view and waits until it
  has loaded before it removes the upload, so its read can no longer reach the hub after the
  removal and fail the step on the 404 a removed picture answers. The dashboard itself is
  unchanged (tsk-rgbnqxkc1xem).
