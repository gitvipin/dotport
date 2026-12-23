# Development and release

Use Python 3.10 or newer. DotPort depends on Pali 2.0.0, which has no runtime dependencies. Keep CLI and browser operations on the same catalog and workflow modules. All tests and demos must use temporary fixture roots, not personal settings.

```sh
python -m pip install -e .
PYTHONPATH=src python -m unittest discover -s tests -v
```

The HTTP tests need permission to bind to 127.0.0.1; no external network is required. For a browser smoke test, start two instances with distinct temporary roots and `--port 0`. Export selected files from one instance, import a subset in the other, and check preview, backup and restore behavior. Confirm line endings and unrelated files remain intact.

## Release checklist

1. Verify the DotPort checkout and origin, review the diff and changelog, and confirm version and license metadata.
2. Run the full fixture suite and cross-root migration, then exercise the browser flow if automation is available.
3. With build-only tools installed in a virtual environment, run `python -m build` and `python -m twine check --strict dist/*` against fresh artifacts.
4. List and inspect the wheel and source archive separately. Verify MIT license, package metadata, Python modules, static resources and templates. Exclude credentials, personal settings, environment directories, backups, exports, caches, and unrelated project files.
5. In a fresh virtual environment, install the wheel with its declared dependency and run `python -m pip check`. Verify version, help, discovery and UI startup against a synthetic root. Keep release artifacts out of Git.
