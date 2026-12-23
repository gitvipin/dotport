# DotPort repository guidance

- Support Python 3.10+ with Pali 2.0.0 as the only third-party runtime dependency. Keep the package in `src/dotport`.
- Keep the CLI and loopback UI on the same configuration catalog and workflows.
- Run tests with `PYTHONPATH=src python -m unittest discover -s tests -v`. Use temporary fixture roots; never test against real home settings.
- Keep credentials, personal configuration data, real backups, exported bundles, and build output out of Git and distributions. Review both archives before release.
