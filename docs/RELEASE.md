# Release

## Versioning

Semantic versioning. The tools pin an exact commit today; they move to a version range after the
first PyPI release. A breaking change to the evidence manifest, the sign-off record, the tool schema
or the skill manifest is a major version.

## Build

```bash
python -m build
python scripts/smoke.py
```

## Publish

Tag `vX.Y.Z` and push. `.github/workflows/release.yml` publishes to PyPI with trusted publishing.
The first release needs the PyPI project and the trusted publisher configured for
`YoraitoAI/yoraito-core`, workflow `release.yml`, environment `pypi`.

## Checks

`ci.yml` runs ruff, the test matrix on 3.11 to 3.13, a wheel build, `twine check`, and a CycloneDX
SBOM. Dependabot watches pip and the actions.
