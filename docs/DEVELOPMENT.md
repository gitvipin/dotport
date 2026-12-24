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

## Rebuild the optional browser editor

The checked-in CodeMirror bundle is served locally and packaged as static
data. Building or installing DotPort from a wheel or sdist does not run Node,
npm, or a frontend server. Rebuild the JavaScript only when changing the
adapter or its dependencies, from a repository checkout:

```sh
cd qa/editor
npm ci --ignore-scripts --no-audit --no-fund
npm run build
```

The build was verified with Node 22.16.0 and npm 10.9.2. It uses the exact
package versions and integrity records in the lockfile. It generates
[the browser module](../src/dotport/static/codemirror.js) and
[third-party notices](../src/dotport/static/THIRD_PARTY_NOTICES.md), and reports
the unminified, minified and gzip sizes. Commit both generated assets with
the source and lockfile when updating the editor. Review new upstream
licenses and copyright notices before adopting a dependency update.

The language modes are Shell and Properties (INI-style Git), TOML from
CodeMirror's legacy stream modes, and standard JSON from its Lezer language
package. The primary CodeMirror and Lezer upstream repositories live under
`code.haverbeke.berlin`; some package metadata still names archived mirrors.
The notices list the upstreams and the full MIT texts from the locked
packages used by the browser bundle. esbuild and its platform binaries are
development-only and are not distributed with DotPort.

The Playwright acceptance script runs both editors against isolated fixtures:

```sh
PYTHONPATH=src python qa/browser.py /tmp/dotport-editor-review
```
