## What changes

<!-- What the change does and why; link the issue it closes (Closes #N). Implementation notes such as a new setting. -->

## Deploy

<!-- "Nothing beyond a normal release", or the steps a release of this needs (settings, Solr fields to rebuild, commands to run). -->

## Definition of done

- [ ] CI is green
- [ ] Test coverage is not lower than on `develop` (CI only fails below the `fail_under` floor of pyproject.toml)
- [ ] Tests cover the change (except for very minor changes)
- [ ] New functions and classes have docstrings
- [ ] `settings.py.template` is updated if the change needs new or changed settings
- [ ] README is updated if the change affects it
- [ ] Screenshots are included if the user interface changes
