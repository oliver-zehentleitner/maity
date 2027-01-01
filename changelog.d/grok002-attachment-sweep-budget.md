### Changed

- hub: the background attachment sweep now pages both expired pending uploads and each
  project's blob listing within fixed per-pass budgets (500 expired pending uploads and 2,000
  listed store keys per pass, including skipped non-blob objects on every S3 page), keeping
  per-project listing progress in memory across passes and rotating across projects so a large
  project does not starve smaller ones; `maity-hub attachments copy-to-s3` pages the bucket
  listing without a per-pass cap.
