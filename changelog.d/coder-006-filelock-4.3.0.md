### Security

- hub: the tools lock (`hub/requirements/tools.txt`) pins filelock 4.3.0
  instead of 4.2.4, which pip-audit reports with new advisories; filelock
  comes in through cachecontrol, a dependency of pip-audit.
