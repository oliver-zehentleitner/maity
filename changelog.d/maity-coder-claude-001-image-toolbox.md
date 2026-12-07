### Changed

- hub: the logo, banner, avatar and attachment paths read an image's type, its
  declared `Content-Type`, its `ETag`, the 1 MiB image cap and the image
  answer headers from one place, and one table gives the type and the name
  extension an accepted image is stored with. Unused code goes: the
  attachment type list, the avatar read that `stored` replaced and the S3
  store's digest read. An account's deletion removes its pictures through the
  avatar module, the instance's attachment total and a project's are one
  count, and the S3 store looks an object up through one request path. No
  behaviour change.
