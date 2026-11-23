# Changelog

## [Unreleased]

### Fixed
- **Enable/disable node toggled blindly.** `jenkins_enable_node` and `jenkins_disable_node` read the node's
  state first; calling "enable" on an online node (or "disable" on an offline one) no longer flips it.
- **Groovy console and pipeline replay broke on `&`, `+`, `%`.** Scripts are now sent as properly encoded form
  fields.
- **Credential XML was not escaped and was wrapped incorrectly.** Values are XML-escaped, and the credential XML
  is posted directly to `createCredentials` as the Credentials plugin expects.
- **Build parameters leaked into URLs.** `jenkins_build` sends parameters in the form body (not the query
  string), stops echoing their values, and returns the queue item id so the build number can be looked up.
  `jenkins_get_queue_item` now shows the build number once the item starts.
- **`jenkins_get_build_log` ignored `start_line` and cut off the end of long logs.** Large logs now keep the
  tail (where failures are), and `start_line` follows a running build via `progressiveText` with the next offset.
- View, node, credential, store, and domain names are URL-encoded; folder descriptions and plugin ids are escaped
  and validated; `jenkins_create_view` submits the form Jenkins expects.
- `jenkins_copy_job` supports jobs in folders.
- `jenkins_list_available_plugins` no longer makes an unused request.
- Author email typo in file headers.

### Added
- `tests/test_jenkins_bugfixes.py`: 13 regression tests against a fake Jenkins.
