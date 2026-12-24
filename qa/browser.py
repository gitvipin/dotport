"""Browser acceptance using Playwright (development-only dependency)."""

import argparse
from contextlib import contextmanager
from importlib.metadata import version
from io import BytesIO
import json
import os
import re
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

from dotport import ConfigStore
from dotport.app_config import load_app_config
from dotport.catalog import targets
from dotport.server import DotPortServer
from dotport.version import __version__
from dotport.workflows import MAX_TEXT
from dotport.workflows import export_zip

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))
from qa_fixtures import CONTENTS, populate


NAV_ITEMS = ["Config Files", "Backups", "Transfer", "Settings", "Help"]


def check_brand(page, url):
    brand = page.locator(".brand")
    expect(brand.locator(".brand-name")).to_have_text(f"DotPort v{version('dotport')}")
    expect(brand.get_by_text(f"v{version('dotport')}", exact=True)).to_be_visible()
    expect(brand.get_by_text("Your environment. Everywhere.", exact=True)).to_be_visible()
    logo = brand.locator("img")
    expect(logo).to_have_css("width", "40px")
    logo.evaluate("(img) => img.decode()")
    favicon = page.locator('link[rel="icon"]')
    expect(favicon).to_have_attribute("href", "/icon.svg")
    expect(favicon).to_have_attribute("type", "image/svg+xml")
    expect(logo).to_have_js_property("currentSrc", url + "/icon.svg")
    response = page.request.get(url + "/icon.svg")
    assert response.ok and response.headers["content-type"].startswith("image/svg+xml")
    assert b"<circle" in response.body()


def monitor(page, url):
    errors, external = [], []
    def console_error(message):
        if message.type == "error":
            errors.append((message.location["url"], message.text))

    page.on("console", console_error)
    page.route(lambda request_url: request_url.startswith(("http://", "https://"))
               and not request_url.startswith(url + "/"), lambda route: route.abort())
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: external.append(request.url)
            if not request.url.startswith(url + "/") and not request.url.startswith("blob:") else None)
    return errors, external


def expect_editor_text(editor, text, engine):
    if engine == "native":
        expect(editor).to_have_value(text)
    else:
        expect(editor.locator(".cm-line")).to_have_text(text.split("\n"))


def paste_text(page, editor, text):
    page.evaluate("(text) => navigator.clipboard.writeText(text)", text)
    editor.focus()
    editor.press("Control+a")
    editor.press("Control+v")


def check_browser(page, url, root, out, engine):
    module_requests = []
    editor_responses = []
    page.on("request", lambda req: module_requests.append(req) if req.url.endswith("/codemirror.js") else None)
    page.on("response", lambda res: editor_responses.append(res) if res.url.endswith("/codemirror.js") else None)
    errors, external = monitor(page, url)
    page.emulate_media(color_scheme="dark")
    response = page.goto(url)
    assert 'data-theme="light" data-editor-theme="dark"' in response.text()
    assert f'data-editor-engine="{engine}"' in response.text()
    expect(page.locator("html")).to_have_css("color-scheme", "light")
    check_brand(page, url)
    nav = page.get_by_role("navigation", name="Primary")
    expect(nav.get_by_role("button")).to_have_text(NAV_ITEMS)
    icons = nav.locator("svg[aria-hidden=true]")
    expect(icons).to_have_count(5)
    expect(icons.first).to_have_css("width", "20px")
    assert len(set(icons.locator("path").evaluate_all("(paths) => paths.map(path => path.getAttribute('d'))"))) == 5

    page.keyboard.press("Tab")
    expect(page.get_by_role("link", name="Skip to content")).to_be_focused()
    page.keyboard.press("Tab")
    expect(nav.get_by_role("button", name="Config Files")).to_be_focused()
    expect(nav.get_by_role("button", name="Config Files")).to_have_attribute("aria-current", "page")
    expect(nav.get_by_role("button", name="Config Files")).to_have_css("outline-style", "solid")
    page.keyboard.press("Tab")
    expect(nav.get_by_role("button", name="Backups")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Backups", exact=True)).to_be_visible()
    expect(page.locator("#panel")).to_be_focused()
    nav.get_by_role("button", name="Config Files").click()
    search = page.get_by_role("searchbox", name="Search configurations")
    expect(page.get_by_role("tab", name="Managed (13)")).to_have_attribute("aria-selected", "true")
    categories = page.locator(".catalog-category")
    expect(categories.locator("h2")).to_have_text(
        ["Shell", "Development tools", "Editors", "AI tools"])
    expect(page.locator(".catalog-category[open]")).to_have_count(0)

    def shot(name):
        page.screenshot(path=out / f"{engine}-{name}.png", animations="disabled", full_page=True)

    expect(categories.locator(".category-tools")).to_have_text(
        ["Aliases · Bash", "Git · Vim · Screen", "VS Code", "Codex · Claude Code"])
    expect(categories.locator(".catalog-count")).to_have_text(
        ["4 files", "5 files", "2 files", "2 files"])
    shot("01-light-configurations")
    development = categories.filter(has=page.get_by_role("heading", name="Development tools"))
    development.locator(":scope > summary").click()
    expect(development.locator("h3")).to_have_text(["Git", "Vim", "Screen"])
    git = development.locator(".catalog-tool").filter(
        has=page.get_by_role("heading", name="Git", exact=True))
    expect(git).to_have_count(1)
    expect(git.get_by_text("Local Git overrides", exact=True)).to_have_count(0)
    expect(git.get_by_role("textbox")).to_have_count(0)
    assert not module_requests
    expect(development.get_by_text("Unsupported path", exact=True)).to_be_visible()
    search.fill("Git")
    expect(page.locator(".catalog-category:visible")).to_have_count(1)
    expect(page.locator(".catalog-tool:visible")).to_have_count(1)
    expect(git.locator("summary strong")).to_have_text([
        "Git preferences", "Git XDG preferences"])
    shot("03-git-files")

    search.fill("DEVELOPMENT TOOLS")
    expect(page.locator(".catalog-tool:visible")).to_have_count(3)
    search.fill("keyboard shortcuts")
    expect(page.locator(".catalog-tool:visible h3")).to_have_text("VS Code")
    expect(page.locator(".catalog-file:visible summary strong")).to_have_text("Keyboard shortcuts")
    search.fill(".config/git/config")
    expect(git.locator(".catalog-file:visible summary strong")).to_have_text("Git XDG preferences")
    shot("04-path-search")
    search.fill("not-a-configuration")
    expect(page.get_by_text("No matching configurations in this tab.")).to_be_visible()

    catalog = targets()
    for key, item in catalog.items():
        if key in {"git-local", "screen"}:
            continue
        # Include the root and use exact path text to distinguish similar files.
        search.fill(str(root / item.path))
        row = page.locator(".catalog-file").filter(
            has=page.locator("summary").get_by_text(str(root / item.path), exact=True))
        row.locator("summary").click()
        expect_editor_text(row.get_by_role("textbox"), CONTENTS[key].replace("\r\n", "\n"), engine)
        if engine == "codemirror":
            expect(row.locator(".cm-lineNumbers")).to_be_visible()
            if key.startswith("vim"):
                expect(row.locator("[class*='tok-']")).to_have_count(0)
            elif key in {"bash", "git", "vscode", "codex"}:
                expect(row.locator("[class*='tok-']").first).to_be_visible()
                shot(f"mode-{key}")
        row.locator("summary").click()

    search.fill("Git XDG preferences")
    row = git.locator(".catalog-file:visible")
    row.locator("summary").click()
    editor = row.get_by_role("textbox")
    expect(editor).to_have_css("color-scheme", "dark")
    expect(editor).to_have_css("caret-color", "rgb(233, 237, 242)")
    editor.focus()
    editor.press("Control+Home")
    editor.press("End")
    editor.press("Space")
    editor.press("x")
    expect_editor_text(editor, CONTENTS["git-xdg"].replace("[core]", "[core] x"), engine)
    editor.press("Control+z")
    expect_editor_text(editor, CONTENTS["git-xdg"], engine)
    editor.press("Control+Shift+z")
    expect_editor_text(editor, CONTENTS["git-xdg"].replace("[core]", "[core] x"), engine)
    editor.press("Control+z")
    expect_editor_text(editor, CONTENTS["git-xdg"], engine)
    # Select text with the keyboard and exercise the real browser clipboard.
    editor.focus()
    editor.press("Control+a")
    editor.press("Control+c")
    assert page.evaluate("navigator.clipboard.readText()") == CONTENTS["git-xdg"]
    page.evaluate("(value) => navigator.clipboard.writeText(value)", "\t# résumé  \n")
    editor.press("Control+v")
    pasted = "\t# résumé  \n"
    expect_editor_text(editor, pasted, engine)
    editor.press("Control+z")
    expect_editor_text(editor, CONTENTS["git-xdg"], engine)
    editor.press("Tab")
    expect(row.get_by_role("button", name="Save", exact=True)).to_be_focused()
    paste_text(page, editor, "[core]\n editor = vim\n")
    shot("05-light-app-dark-editor")
    page.set_viewport_size({"width": 320, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    expect(editor).to_be_visible()
    shot("mobile-editor")
    page.set_viewport_size({"width": 1440, "height": 900})
    search.fill("aliases")
    search.fill("Git XDG preferences")
    expect_editor_text(editor, "[core]\n editor = vim\n", engine)
    def dismiss_draft(dialog):
        assert "Discard unsaved" in dialog.message
        dialog.dismiss()

    page.once("dialog", dismiss_draft)
    nav.get_by_role("button", name="Settings").click()
    expect_editor_text(editor, "[core]\n editor = vim\n", engine)
    page.once("dialog", dismiss_draft)
    with page.expect_event("dialog"):
        page.get_by_role("button", name="Refresh").click()
    expect_editor_text(editor, "[core]\n editor = vim\n", engine)
    row.get_by_role("button", name="Save", exact=True).click()
    expect(page.locator("#message")).to_contain_text("Saved. Backup:")
    assert (root / catalog["git-xdg"].path).read_text() == "[core]\n editor = vim\n"
    assert (root / catalog["git"].path).read_text() == CONTENTS["git"]
    (root / catalog["git-xdg"].path).write_text("# external update\n")
    paste_text(page, editor, "# stale draft\n")
    row.get_by_role("button", name="Save", exact=True).click()
    expect(page.locator("#message")).to_contain_text("changed")
    assert (root / catalog["git-xdg"].path).read_text() == "# external update\n"
    # Chromium reports the intentionally rejected stale save as a resource error.
    errors.remove((url + "/api/save", "Failed to load resource: the server responded with a status of 400 (Bad Request)"))
    paste_text(page, editor, "[core]\n editor = vim\n")

    search.fill("Local Git overrides")
    page.get_by_role("tab", name="Missing (1)").click()
    missing = page.locator(".catalog-file:visible")
    missing.locator("summary").click()
    expect(missing.get_by_role("textbox")).to_have_count(0)
    assert not (root / catalog["git-local"].path).exists()
    missing.get_by_role("button", name="Create file").click()
    expect(page.get_by_role("tab", name="Managed (1)")).to_have_attribute("aria-selected", "true")
    expect_editor_text(missing.get_by_role("textbox"), "", engine)
    assert (root / catalog["git-local"].path).read_bytes() == b""

    search.fill("Shared aliases")
    alias = page.locator(".catalog-file:visible")
    alias.locator("summary").click()
    edited_aliases = "alias greet='echo café'  \n\t# 保持\n"
    paste_text(page, alias.get_by_role("textbox"), edited_aliases)
    alias.get_by_role("button", name="Save", exact=True).click()
    expect(page.locator("#message")).to_contain_text("Saved. Backup:")
    alias_path = root / catalog["alias"].path
    assert alias_path.read_bytes() == edited_aliases.replace("\n", "\r\n").encode()
    alias.get_by_role("button", name="Save", exact=True).click()
    expect(page.locator("#message")).to_have_text("No change.")
    assert alias_path.read_bytes() == edited_aliases.replace("\n", "\r\n").encode()
    alias_path.write_bytes(CONTENTS["alias"].encode())

    # Exercise the editor near the supported size limit, with inert markup,
    # LF, a final unterminated line, and text large enough for virtualization.
    search.fill(".codex/config.toml")
    large_row = page.locator(".catalog-file:visible")
    large_row.locator("summary").click()
    large_editor = large_row.get_by_role("textbox")
    large_text = ("# <script>throw Error('inert')</script> résumé  \n" *
                  (MAX_TEXT // 54)) + "broken ="
    assert MAX_TEXT * .9 < len(large_text.encode()) <= MAX_TEXT
    paste_text(page, large_editor, large_text)
    large_row.get_by_role("button", name="Save", exact=True).click()
    expect(page.locator("#message")).to_contain_text("Saved. Backup:")
    assert (root / catalog["codex"].path).read_bytes() == large_text.encode()
    expect(large_row.locator("script")).to_have_count(0)

    search.fill("Screen")
    unsupported = page.locator(".catalog-file:visible")
    unsupported.locator("summary").click()
    expect(unsupported.get_by_text("DotPort cannot open this path.", exact=False)).to_be_visible()
    expect(unsupported.get_by_role("textbox")).to_have_count(0)

    search.fill("")
    nav.get_by_role("button", name="Backups").click()
    expect(page.get_by_role("button", name="Restore", exact=True).first).to_be_visible()
    expect(page.locator(".cm-editor, .editor-host textarea")).to_have_count(0)
    shot("06-backups")

    nav.get_by_role("button", name="Transfer").click()
    transfer = page.get_by_role("navigation", name="Transfer views")
    expect(transfer.get_by_role("button")).to_have_text(["Export", "Import"])
    expect(transfer.get_by_role("button", name="Export")).to_have_attribute("aria-current", "page")
    expect(page.get_by_role("heading", name="Export environment")).to_be_visible()
    shot("07-transfer-export")
    page.get_by_role("checkbox", name="Shared aliases", exact=True).check()
    page.get_by_role("button", name="Review export (1)", exact=True).click()
    with page.expect_download() as download:
        page.get_by_role("button", name="Download ZIP (1)", exact=True).click()
    bundle = download.value.path().read_bytes()
    (root / catalog["alias"].path).write_text("# local change before import\n")
    transfer.get_by_role("button", name="Import").click()
    expect(transfer.get_by_role("button", name="Import")).to_have_attribute("aria-current", "page")
    page.get_by_label("DotPort archive or JSON manifest").set_input_files(
        {"name": "fixture.zip", "mimeType": "application/zip", "buffer": bundle})
    page.get_by_role("button", name="Preview import").click()
    expect(page.get_by_text("Changed", exact=True)).to_be_visible()
    shot("08-transfer-import")
    page.get_by_role("checkbox", name="Shared aliases", exact=True).check()
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="Apply selected files (1)", exact=True).click()
    expect(page.get_by_text("Selected configurations applied.")).to_be_visible()
    assert (root / catalog["alias"].path).read_bytes() == CONTENTS["alias"].encode()

    nav.get_by_role("button", name="Settings").click()
    expect(page.get_by_text(str(root / ".dotport/config.ini"), exact=True)).to_be_visible()
    expect(page.get_by_text(str(root / ".dotport/dotport.log"), exact=True)).to_be_visible()
    expect(page.get_by_label("Application theme")).to_have_value("light")
    expect(page.get_by_role("combobox", name="Log level", exact=True)).to_have_value("DEBUG")
    expect(page.get_by_text("Running log level: DEBUG.", exact=False)).to_be_visible()
    shot("09-settings")

    nav.get_by_role("button", name="Help").click()
    expect(page.locator(".help-topics h2")).to_have_text([
        "Install and upgrade", "Start the UI", "Find and edit configurations",
        "Backups and restoration", "Export and import", "Application configuration and themes",
        "Logging", "Troubleshooting"])
    shot("10-help")

    for width in (320, 390):
        page.set_viewport_size({"width": width, "height": 844})
        for name in NAV_ITEMS:
            nav.get_by_role("button", name=name, exact=True).click()
            expect(page.get_by_role("heading", name=name, exact=True)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (width, name)
        nav.get_by_role("button", name="Config Files").click()
        expect(page.get_by_text(f"v{__version__}", exact=True)).to_be_visible()
        expect(page.get_by_text("Your environment. Everywhere.", exact=True)).to_be_visible()
    shot("11-mobile-configurations")
    assert not errors, errors
    assert not external, external
    assert len(module_requests) == (1 if engine == "codemirror" else 0)
    if editor_responses:
        timing = module_requests[0].timing
        print(f"Cold loopback CodeMirror request: {timing['responseEnd']:.1f} ms; "
              f"{module_requests[0].sizes()['responseBodySize']} body bytes")
    print(f"PASS ({engine}): branding, navigation, keyboard, catalog, drafts, revision checks, backups, "
          "ZIP export and import, Settings, Help, 320/390px layouts, no console errors or external requests")


@contextmanager
def running_server(root):
    with DotPortServer(ConfigStore(root), 0) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.origin
        finally:
            server.shutdown()
            worker.join()


def check_theme(browser, root, ini, data, app_theme, editor_theme, out, *, warns=False, fallback=None):
    ini.write_bytes(data)
    config = load_app_config(root, initialize=True)
    assert (config.theme, config.editor_theme) == (app_theme, editor_theme)
    assert bool(config.warning) == warns
    with running_server(root) as url, browser.new_context(viewport={"width": 1440, "height": 900}) as context:
        page = context.new_page()
        errors, external = monitor(page, url)
        if fallback == "load":
            page.route("**/codemirror.js", lambda route: route.fulfill(status=404, body="Missing"))
        elif fallback == "initialize":
            page.route("**/codemirror.js", lambda route: route.fulfill(
                content_type="text/javascript",
                body="export function createCodeMirrorEditor() { throw new Error('init failure'); }"))
        page.emulate_media(color_scheme="light")
        response = page.goto(url)
        assert f'data-theme="{app_theme}" data-editor-theme="{editor_theme}"' in response.text()
        expect(page.locator("html")).to_have_css("color-scheme", app_theme)
        page.get_by_role("searchbox", name="Search configurations").fill("Git XDG preferences")
        row = page.locator(".catalog-file:visible")
        row.locator("summary").click()
        editor = row.get_by_role("textbox")
        expect(editor).to_have_css("color-scheme", editor_theme)
        if fallback:
            expect(page.get_by_text("CodeMirror is unavailable. Using the native text editor.")).to_be_visible()
            expect(row.locator("textarea")).to_be_visible()
            content = f"# fallback after {fallback} failure\n"
            editor.fill(content)
            row.get_by_role("button", name="Save", exact=True).click()
            expect(page.locator("#message")).to_contain_text("Saved. Backup:")
            assert (root / targets()["git-xdg"].path).read_bytes() == content.encode()
            if fallback == "load":
                errors.remove((url + "/codemirror.js",
                               "Failed to load resource: the server responded with a status of 404 (Not Found)"))
        else:
            expect(row.locator(".cm-editor")).to_be_visible()
            tokens = row.locator("[class*='tok-']")
            if config.syntax_highlighting:
                expect(tokens.first).to_be_visible()
            else:
                expect(tokens).to_have_count(0)
        if app_theme == editor_theme == "light" and not warns and not fallback:
            page.screenshot(path=out / "12-light-app-light-editor.png", animations="disabled")
        page.get_by_role("button", name="Settings", exact=True).click()
        expect(page.get_by_label("Application theme")).to_have_value(app_theme)
        expect(page.get_by_label("Editor theme")).to_have_value(editor_theme)
        assert not errors, errors
        assert not external, external
    assert ini.read_bytes() == data
    print(f"PASS: {app_theme} application and {editor_theme} editor; existing INI preserved")


def check_cleanup(browser, root, ini, data):
    for engine in ("codemirror", "native"):
        ini.write_bytes(data + f"[editor]\nengine = {engine}\n".encode())
        with running_server(root) as url, browser.new_context() as context:
            page = context.new_page()
            errors, external = monitor(page, url)
            if engine == "codemirror":
                page.route(url + "/codemirror.js", lambda route: route.fulfill(
                    content_type="text/javascript",
                    body="""
                    import {createCodeMirrorEditor as create} from "/codemirror.js?original";
                    export function createCodeMirrorEditor(...args) {
                        const editor = create(...args);
                        const destroy = editor.destroy;
                        editor.destroy = () => {
                            destroy();
                            globalThis.destroyedEditors = (globalThis.destroyedEditors ?? 0) + 1;
                        };
                        return editor;
                    }
                    """))
            page.goto(url)
            page.get_by_role("searchbox").fill("Git XDG preferences")
            row = page.locator(".catalog-file:visible")
            row.locator("summary").click()
            old_editor = row.get_by_role("textbox").element_handle()
            expect(row.get_by_role("button", name="Save", exact=True)).to_be_visible()
            nav = page.get_by_role("navigation", name="Primary")
            nav.get_by_role("button", name="Settings", exact=True).click()
            if engine == "codemirror":
                assert page.evaluate("globalThis.destroyedEditors") == 1
            else:
                # A detached input must not still register application drafts.
                old_editor.evaluate("""node => {
                    node.value = "detached";
                    node.dispatchEvent(new Event("input"));
                }""")
                nav.get_by_role("button", name="Help", exact=True).click()
                expect(page.get_by_role("heading", name="Help", exact=True)).to_be_visible()
            old_editor.dispose()
            assert not errors, errors
            assert not external, external
        print(f"PASS ({engine}): editor resources cleaned up after navigation")


def check_registration(browser, root, out, engine, theme):
    populate(root)
    (root / ".gitconfig_local").unlink()
    (root / ".zshrc").write_text("# synthetic Zsh settings\n")
    (root / ".tmux.conf").write_text("# synthetic Tmux settings\n")
    custom = root / ".sample.json"
    custom.write_text('{"fixture": 1}\n')
    (root / "directory").mkdir()
    ini = root / ".dotport" / "config.ini"
    ini.parent.mkdir(mode=0o700)
    ini.write_text(f"[ui]\ntheme = {theme}\n[editor]\nengine = {engine}\n")

    def tab(name):
        return page.get_by_role("tab", name=re.compile("^" + name))

    def shot(name, *, full_page=True):
        page.screenshot(path=out / f"{engine}-{name}.png", animations="disabled", full_page=full_page)

    def open_row(query):
        page.get_by_role("searchbox").fill(query)
        row = page.locator(".catalog-file:visible").filter(has=page.locator("summary"))
        expect(row).to_have_count(1)
        row.locator("summary").click()
        return row

    with running_server(root) as url, browser.new_context(
            viewport={"width": 1440, "height": 900},
            permissions=["clipboard-read", "clipboard-write"]) as context:
        page = context.new_page()
        errors, external = monitor(page, url)
        rejected = []
        page.on("response", lambda response: rejected.append(response.url)
                if response.status == 400 else None)
        page.goto(url)
        expect(page.locator("html")).to_have_css("color-scheme", theme)
        check_brand(page, url)
        nav = page.get_by_role("navigation", name="Primary")
        expect(nav.get_by_role("button")).to_have_text(NAV_ITEMS)
        shot(f"m06-{theme}-desktop", full_page=False)
        if theme == "light":
            preview = page.locator(".brand img")
            preview.evaluate("(img) => { img.width = 16; img.height = 16; }")
            preview.screenshot(path=out / "m06-favicon-16px.png")
            preview.evaluate("(img) => { img.width = 40; img.height = 40; }")
        page.set_viewport_size({"width": 320, "height": 844})
        for name in [*NAV_ITEMS[1:], NAV_ITEMS[0]]:
            link = nav.get_by_role("button", name=name, exact=True)
            link.click()
            expect(link).to_have_attribute("aria-current", "page")
            expect(page.get_by_role("heading", name=name, exact=True)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (theme, name)
        expect(page.locator(".brand").get_by_text("Your environment. Everywhere.", exact=True)).to_be_visible()
        page.evaluate("window.scrollTo(0, 0)")
        shot(f"m06-{theme}-mobile", full_page=False)
        page.set_viewport_size({"width": 1440, "height": 900})
        expect(tab("Managed")).to_have_attribute("aria-selected", "true")
        expect(tab("Discovered")).to_have_text("Discovered (2)")
        expect(page.get_by_text("Local Git overrides", exact=True)).to_have_count(0)
        expect(page.get_by_text("Zsh interactive startup", exact=True)).to_have_count(0)
        page.get_by_role("heading", name="Development tools", exact=True).click()
        shot("m05c-managed")

        tab("Managed").focus()
        page.keyboard.press("ArrowRight")
        expect(tab("Discovered")).to_be_focused()
        expect(tab("Discovered")).to_have_attribute("aria-selected", "true")
        shot("m05c-discovered")
        search = page.get_by_role("searchbox")
        search.fill("Local Git overrides")
        expect(tab("Missing")).to_have_text("Missing (1)")
        expect(page.get_by_text("No matching configurations in this tab.")).to_be_visible()
        tab("Missing").click()
        expect(search).to_have_value("Local Git overrides")
        expect(page.get_by_text("Managed · missing", exact=True)).to_be_visible()
        expect(page.locator(".editor-host")).to_have_count(0)
        search.fill("")
        page.get_by_text("Development tools", exact=True).click()
        expect(page.locator(".candidate-row:visible").get_by_text("Not registered")).to_be_visible()
        shot("m05c-missing")

        tab("Discovered").click()
        row = page.locator(".candidate-row").filter(has_text="Zsh interactive startup")
        row.get_by_label("Category").select_option("Development tools")
        row.get_by_role("button", name="Manage", exact=True).click()
        expect(tab("Managed")).to_have_attribute("aria-selected", "true")
        expect(tab("Discovered")).to_have_text("Discovered (1)")
        row = open_row("Zsh interactive startup")
        expect(row.get_by_role("textbox")).to_be_visible()
        expect(page.get_by_role("heading", name="Development tools", exact=True)).to_be_visible()

        def add_dialog(path):
            page.get_by_role("button", name="Add File", exact=True).click()
            dialog = page.get_by_role("dialog", name="Add File")
            dialog.get_by_label("File path").fill(path)
            return dialog

        dialog = add_dialog("~/.sample.json")
        expect(dialog.get_by_label("Display name")).to_have_attribute("placeholder", ".sample.json")
        expect(dialog.get_by_label("Syntax highlighting")).to_have_value("json")
        dialog.get_by_label("Display name").fill("Sample settings")
        dialog.get_by_label("Category").fill("Fixture tools")
        shot("m05c-add-file", full_page=False)
        page.set_viewport_size({"width": 320, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.set_viewport_size({"width": 1440, "height": 900})
        label = '<img src=x onerror="alert(1)">'
        dialog.get_by_label("Display name").fill(label)
        dialog.get_by_role("button", name="Register file").click()
        expect(dialog).to_have_count(0)
        expect(page.locator(".catalog-file img")).to_have_count(0)
        row = open_row(label)
        expect(row.get_by_text(label, exact=True)).to_be_visible()
        editor = row.get_by_role("textbox")
        expect_editor_text(editor, '{"fixture": 1}\n', engine)
        if engine == "codemirror":
            expect(editor.locator(".tok-number")).to_have_text("1")

        paste_text(page, editor, '{"fixture": 2}\n')
        page.once("dialog", lambda dialog: dialog.dismiss())
        tab("Missing").click()
        expect_editor_text(editor, '{"fixture": 2}\n', engine)
        def protect_draft(dialog):
            if "Stop managing" in dialog.message:
                dialog.accept()
            else:
                assert "Discard unsaved" in dialog.message
                dialog.dismiss()
                page.remove_listener("dialog", protect_draft)
        page.on("dialog", protect_draft)
        row.get_by_role("button", name="Unmanage", exact=True).click()
        expect_editor_text(editor, '{"fixture": 2}\n', engine)
        row.get_by_role("button", name="Save", exact=True).click()
        expect(page.locator("#message")).to_contain_text("Saved. Backup:")
        assert custom.read_text() == '{"fixture": 2}\n'

        row.get_by_role("button", name="Edit registration").click()
        dialog = page.get_by_role("dialog", name="Edit registration")
        dialog.get_by_label("Display name").fill("Personal fixture")
        dialog.get_by_label("Category").fill("Editors")
        dialog.get_by_label("Syntax highlighting").select_option("text")
        dialog.get_by_role("button", name="Save registration").click()
        expect(dialog).to_have_count(0)
        row = open_row("Personal fixture")
        expect(row.get_by_role("textbox")).to_be_visible()
        expect(row.locator(".tok-number")).to_have_count(0)
        registry = ConfigStore(root).registry
        key = next(key for key, entry in registry.active().items() if entry.path == custom.name)

        page.once("dialog", lambda dialog: dialog.accept())
        row.get_by_role("button", name="Unmanage", exact=True).click()
        expect(page.locator("#message")).to_contain_text("File unmanaged")
        assert not registry.registrations()[key].enabled
        assert custom.read_text() == '{"fixture": 2}\n'
        nav = page.get_by_role("navigation", name="Primary")
        nav.get_by_role("button", name="Backups").click()
        expect(page.get_by_role("heading", name="Personal fixture", exact=True)).to_be_visible()
        expect(page.get_by_text(custom.name, exact=True)).to_be_visible()
        expect(page.get_by_text("Management disabled", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="Restore", exact=True)).to_have_count(0)
        nav.get_by_role("button", name="Config Files").click()
        tab("Discovered").click()
        page.get_by_role("button", name="Re-enable", exact=True).click()
        expect(tab("Managed")).to_have_attribute("aria-selected", "true")
        expect(page.locator("#message")).to_have_text("File is now managed.")
        assert registry.active()[key].label == "Personal fixture"

        subprocess.run([sys.executable, "-m", "dotport", "--root", str(root), "files",
                        "update", key, "--name", "CLI fixture"], check=True, capture_output=True)
        page.get_by_role("button", name="Refresh", exact=True).click()
        expect(page.locator(".catalog-file summary").filter(has_text="CLI fixture")).to_have_count(1)
        row = open_row("CLI fixture")
        expect(row.get_by_role("textbox")).to_be_visible()

        for path, message in (("~/.sample.json", "already registered"), ("~/../escape", "relative"),
                              ("directory", "unsupported")):
            dialog = add_dialog(path)
            dialog.get_by_role("button", name="Register file").click()
            expect(dialog.get_by_role("alert")).to_contain_text(message)
            dialog.get_by_role("button", name="Cancel").click()

        dialog = add_dialog("~/.fixtures/missing.toml")
        dialog.get_by_label("Display name").fill("Missing fixture")
        dialog.get_by_role("button", name="Register file").click()
        expect(tab("Missing")).to_have_attribute("aria-selected", "true")
        page.get_by_role("searchbox").fill("Missing fixture")
        expect(page.locator(".catalog-file:visible").get_by_text("Managed · missing", exact=True)).to_be_visible()
        expect(page.locator(".editor-host")).to_have_count(0)
        assert not (root / ".fixtures").exists()
        assert rejected == [url + "/api/registry/add"] * 3, rejected
        assert all(resource == url + "/api/registry/add" and "status of 400" in message
                   for resource, message in errors), errors
        assert not external, external

    with running_server(root) as url, browser.new_context() as context:
        page = context.new_page()
        page.goto(url)
        expect(tab("Managed")).to_have_attribute("aria-selected", "true")
        expect_editor_text(open_row("CLI fixture").get_by_role("textbox"), '{"fixture": 2}\n', engine)
        tab("Missing").click()
        page.get_by_role("searchbox").fill("Missing fixture")
        expect(page.locator(".catalog-file:visible").get_by_text("Managed · missing", exact=True)).to_be_visible()
        assert not (root / ".fixtures").exists()
    print(f"PASS ({engine}, {theme}): discovery, registration, validation, backups, drafts, CLI changes and restart")


def check_transfer_selection(browser, root, out, theme):
    root.mkdir()
    catalog = targets()
    for key in ("alias", "alias-local", "bash", "bash-profile", "vim", "screen"):
        (root / catalog[key].path).write_text(f"# Synthetic {key}\n")
    (root / ".zshrc").write_text("# Discovered only\n")
    (root / catalog["git-local"].path).mkdir()
    custom = root / "local-tool.toml"
    custom.write_text("enabled = true\n")
    outside = root.parent / f"{theme}-outside-git"
    outside.write_text("# Exported Git settings\n")
    (root / catalog["git"].path).symlink_to(outside)
    ini = root / ".dotport" / "config.ini"
    ini.parent.mkdir(mode=0o700)
    ini.write_text(f"[ui]\ntheme = {theme}\n")
    registry = ConfigStore(root).registry
    registry.add("local-tool", custom.name, name="Local tool preferences", category="Workspace tools")
    registry.set_enabled("screen", False)

    with running_server(root) as url, browser.new_context(viewport={"width": 1280, "height": 900}) as context:
        page = context.new_page()
        errors, external = monitor(page, url)
        page.goto(url)
        expect(page.locator("html")).to_have_css("color-scheme", theme)
        page.get_by_role("button", name="Transfer", exact=True).click()

        def check(name):
            return page.get_by_role("checkbox", name=name, exact=True)

        def count(value):
            bar = page.locator(".transfer-selection-bar")
            expect(bar.get_by_role("status")).to_have_text(f"{value} selected")

        def action(name, count):
            return page.get_by_role("button", name=f"{name} ({count})", exact=True)

        def select_all():
            page.get_by_role("button", name="Select All", exact=True).click()

        def clear_all():
            page.get_by_role("button", name="Clear All", exact=True).click()

        def approve(label, verb):
            def confirm(dialog):
                assert verb in dialog.message and str(outside) in dialog.message
                dialog.accept()
            page.once("dialog", confirm)
            page.get_by_role("button", name=f"Approve link for {label}", exact=True).click()

        for name in ("Screen preferences", "Git XDG preferences", "Zsh interactive startup"):
            expect(check(name)).to_have_count(0)
        expect(page.get_by_role("heading", name="Workspace tools", exact=True)).to_be_visible()
        expect(check("Workspace tools")).to_have_count(0)  # No second toggle for a single file.
        expect(action("Review export", 0)).to_be_disabled()
        shell = check("Shell")
        expect(shell).not_to_be_checked()
        shell.focus()
        page.keyboard.press("Space")
        expect(shell).to_be_checked()
        count(4)
        check("Shared aliases").uncheck()
        expect(shell).to_have_js_property("indeterminate", True)
        expect(page.get_by_text("3/4 selected", exact=True)).to_be_visible()
        clear_all()
        count(0)
        expect(shell).to_have_js_property("indeterminate", False)
        expect(shell).not_to_be_checked()
        select_all()
        count(6)
        expect(check("Git preferences")).to_be_disabled()
        expect(check("Git preferences")).not_to_be_checked()
        expect(check("Local Git overrides")).to_be_disabled()
        expect(check("Local Git overrides")).not_to_be_checked()
        approve("Git preferences", "read")
        expect(check("Git preferences")).to_be_enabled()
        expect(check("Git preferences")).to_be_focused()
        select_all()
        count(7)
        check("Bash startup").uncheck()
        check("Bash login").uncheck()
        count(5)
        expect(shell).to_have_js_property("indeterminate", True)
        expect(page.get_by_text("2/4 selected", exact=True)).to_be_visible()
        page.evaluate("window.scrollTo(0, 0)")
        page.screenshot(path=out / f"m07a-{theme}-export.png", full_page=True, animations="disabled")
        page.set_viewport_size({"width": 320, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.set_viewport_size({"width": 1280, "height": 900})
        action("Review export", 5).click()
        expect(action("Download ZIP", 5)).to_be_enabled()
        check("Local tool preferences").uncheck()
        expect(action("Download ZIP", 5)).to_have_count(0)
        check("Local tool preferences").check()
        action("Review export", 5).click()
        with page.expect_download() as download:
            action("Download ZIP", 5).click()
        bundle = download.value.path().read_bytes()
        with ZipFile(BytesIO(bundle)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["version"] == 2
            entries = manifest["configurations"]
            assert archive.read("files/local-tool.toml") == b"enabled = true\n"
        assert set(entries) == {"alias", "alias-local", "git", "vim", "local-tool"}
        assert entries["local-tool"]["path"] == "local-tool.toml"

        shared = root / catalog["alias"].path
        shared.write_text("# Destination aliases\n")
        vim = root / catalog["vim"].path
        vim.unlink()
        vim.mkdir()
        custom.unlink()
        outside.write_text("# Destination Git settings\n")
        page.get_by_role("navigation", name="Transfer views").get_by_role("button", name="Import").click()
        page.get_by_label("DotPort archive or JSON manifest").set_input_files(
            {"name": "selection.zip", "mimeType": "application/zip", "buffer": bundle})
        page.get_by_role("button", name="Preview import").click()
        expect(action("Apply selected files", 0)).to_be_disabled()
        for label in ("New", "Changed", "Unchanged", "Blocked"):
            expect(page.locator(".transfer-file-state").get_by_text(label, exact=True).first).to_be_visible()
        unchanged = check("Local aliases")
        expect(unchanged).to_be_disabled()
        expect(page.locator(".transfer-file.ineligible").get_by_text("Already matches the archive.")).to_be_visible()
        expect(check("Vim preferences")).to_be_disabled()
        expect(check("Git preferences")).to_be_disabled()
        select_all()
        count(2)
        expect(unchanged).not_to_be_checked()
        expect(check("Vim preferences")).not_to_be_checked()
        expect(check("Git preferences")).not_to_be_checked()
        expect(check("Local tool preferences")).to_be_checked()
        page.evaluate("window.scrollTo(0, 0)")
        page.screenshot(path=out / f"m07a-{theme}-import.png", full_page=True, animations="disabled")
        page.set_viewport_size({"width": 320, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.set_viewport_size({"width": 1280, "height": 900})
        clear_all()
        count(0)
        expect(action("Apply selected files", 0)).to_be_disabled()
        check("Shell").check()
        count(1)
        check("Local tool preferences").check()
        approve("Git preferences", "read and write")
        expect(check("Git preferences")).to_be_enabled()
        expect(check("Git preferences")).not_to_be_checked()
        count(2)
        select_all()
        count(3)
        check("Git preferences").uncheck()
        count(2)
        assert shared.read_text() == "# Destination aliases\n" and not custom.exists()
        page.once("dialog", lambda dialog: dialog.dismiss())
        action("Apply selected files", 2).click()
        assert shared.read_text() == "# Destination aliases\n" and not custom.exists()
        page.once("dialog", lambda dialog: dialog.accept())
        action("Apply selected files", 2).click()
        expect(page.get_by_text("Selected configurations applied.")).to_be_visible()
        assert shared.read_text() == "# Synthetic alias\n" and custom.read_text() == "enabled = true\n"
        assert outside.read_text() == "# Destination Git settings\n" and vim.is_dir()
        assert any(record["target"] == catalog["alias"].path and record["kind"] == "file"
                   for record in ConfigStore(root).backups())
        assert not errors and not external, (errors, external)
    print(f"PASS ({theme}): transfer selection, mixed states, link approvals, responsive layout and ZIP round trip")


def check_import_registration(browser, root):
    source = root / "source"
    destination = root / "destination"
    source.mkdir(parents=True)
    destination.mkdir()
    store = ConfigStore(source)
    store.registry.add("portable", ".config/tool/config.ini", name="Portable fixture",
                       category="Fixture tools", syntax="ini")
    store.registry.add("disabled", ".disabled", name="Source disabled fixture")
    store.write(".config/tool/config.ini", b"[fixture]\r\nname = demo\r\n", create_parents=True)
    store.write(".disabled", b"# Synthetic\n")
    store.write(".aliases", b"# Synthetic aliases\n")
    bundle = export_zip(store, ["portable", "alias", "disabled"])
    local = ConfigStore(destination).registry
    local.add("disabled", "local.ini", name="Local fixture", category="Local")
    local.set_enabled("disabled", False)
    with running_server(destination) as url, browser.new_context() as context:
        page = context.new_page()
        errors, external = monitor(page, url)
        page.goto(url)
        page.get_by_role("button", name="Transfer", exact=True).click()
        page.get_by_role("navigation", name="Transfer views").get_by_role("button", name="Import").click()
        page.get_by_label("DotPort archive or JSON manifest").set_input_files(
            {"name": "portable.zip", "mimeType": "application/zip", "buffer": bundle})
        page.get_by_role("button", name="Preview import").click()
        expect(page.get_by_text("Registration required", exact=True)).to_have_count(2)
        page.get_by_role("button", name="Select All", exact=True).click()
        expect(page.get_by_role("button", name="Apply selected files (1)")).to_be_enabled()

        page.get_by_role("button", name="Register File for Portable fixture").click()
        dialog = page.get_by_role("dialog", name="Register File")
        expect(dialog.get_by_label("File path")).to_have_value(".config/tool/config.ini")
        expect(dialog.get_by_label("Display name")).to_have_value("Portable fixture")
        expect(dialog.get_by_label("Category")).to_have_value("Fixture tools")
        expect(dialog.get_by_label("Syntax highlighting")).to_have_value("ini")
        expect(dialog.get_by_text("persists even if", exact=False)).to_be_visible()
        dialog.get_by_label("File path").fill("alternate/tool.ini")
        dialog.get_by_role("button", name="Register File", exact=True).click()
        expect(dialog).to_have_count(0)
        expect(page.get_by_role("checkbox", name="Portable fixture")).to_be_enabled()
        assert not (destination / "alternate").exists()
        assert local.active()["portable"].path == "alternate/tool.ini"

        page.once("dialog", lambda dialog: dialog.accept())
        page.get_by_role("button", name="Re-enable File for Local fixture").click()
        expect(page.get_by_role("checkbox", name="Local fixture")).to_be_enabled()
        assert not (destination / "local.ini").exists()
        assert local.active()["disabled"].label == "Local fixture"
        page.get_by_role("checkbox", name="Portable fixture").check()
        page.once("dialog", lambda dialog: dialog.dismiss())
        page.get_by_role("button", name="Apply selected files (2)").click()
        assert local.active()["portable"].path == "alternate/tool.ini"
        assert not (destination / "alternate").exists()
        page.once("dialog", lambda dialog: dialog.accept())
        page.get_by_role("button", name="Apply selected files (2)").click()
        expect(page.get_by_text("Selected configurations applied.")).to_be_visible()
        assert (destination / "alternate/tool.ini").read_bytes() == b"[fixture]\r\nname = demo\r\n"
        assert not (destination / ".config").exists() and not (destination / "local.ini").exists()
        assert not errors and not external, (errors, external)
    print("PASS: v2 custom registration, alternate path, re-enablement and cancellation")


def check_backup_recovery(browser, root, out, theme):
    root.mkdir()
    ini = root / ".dotport" / "config.ini"
    ini.parent.mkdir(mode=0o700)
    ini.write_text(f"[ui]\ntheme = {theme}\n")
    store = ConfigStore(root)
    alias = root / ".aliases"
    alias.write_bytes(b"# Original aliases\r\nalias ll='ls -l'  \r\n")
    store.registry.add("tool", ".config/tool/settings.ini", name="Tool preferences", category="Editors")
    store.registry.add("disabled", ".disabled", name="Dormant preferences", category="Custom")

    with running_server(root) as url, browser.new_context(viewport={"width": 1280, "height": 900}) as context:
        page = context.new_page()
        errors, external = monitor(page, url)
        page.goto(url)
        nav = page.get_by_role("navigation", name="Primary")
        nav.get_by_role("button", name="Backups").click()
        expect(page.get_by_text("No backups yet.", exact=False)).to_be_visible()
        first = store.backup(".aliases")
        store.write_result(".aliases", b"# Revised aliases\r\n", reason="edit")
        second = store.backup(".aliases")
        store.write(".config/tool/settings.ini", b"[fixture]\r\noption = true\r\n", create_parents=True)
        store.backup(".config/tool/settings.ini")
        (root / ".config/tool/settings.ini").unlink()
        store.write(".disabled", b"# Archived disabled file\n")
        store.backup(".disabled")
        store.registry.set_enabled("disabled", False)
        page.get_by_role("button", name="Refresh", exact=True).click()
        search = page.get_by_role("searchbox", name="Search backups")
        expect(search).to_be_visible()
        group = page.locator(".backup-groups article").filter(has=page.get_by_role("heading", name="Shared aliases"))
        expect(group.locator("li").first).to_contain_text(second)
        expect(group.locator("time")).to_have_count(3)
        expect(group.get_by_text("Before save", exact=True)).to_be_visible()
        expect(page.get_by_text("Management disabled", exact=True)).to_be_visible()
        page.screenshot(path=out / f"m07c-{theme}-inventory.png", full_page=True, animations="disabled")

        search.fill("Tool preferences")
        expect(page.locator(".backup-groups article:visible")).to_have_count(1)
        search.fill(".config/tool/settings.ini")
        expect(page.get_by_role("heading", name="Tool preferences")).to_be_visible()
        expect(group).not_to_be_visible()
        search.fill("not-a-configuration")
        expect(page.get_by_text("No backups match your search.")).to_be_visible()
        search.fill("")

        group.locator("li").filter(has_text=first).get_by_role("button", name="Restore", exact=True).click()
        dialog = page.get_by_role("dialog", name="Review backup")
        expect(dialog.get_by_label("Backup contents")).to_contain_text("Original aliases")
        expect(dialog.get_by_text(first, exact=True)).to_be_visible()
        expect(dialog.get_by_text(str(alias), exact=True)).to_be_visible()
        expect(dialog.get_by_text("DotPort will back up the current file before changing it.")).to_be_visible()
        page.screenshot(path=out / f"m07c-{theme}-restore-preview.png", animations="disabled")
        dialog.get_by_role("button", name="Cancel", exact=True).click()
        assert alias.read_bytes() == b"# Revised aliases\r\n"
        group.locator("li").filter(has_text=first).get_by_role("button", name="Restore", exact=True).click()
        dialog.get_by_role("button", name="Confirm restore", exact=True).click()
        expect(page.locator("#message")).to_contain_text("Restored. Backup:")
        assert alias.read_bytes() == b"# Original aliases\r\nalias ll='ls -l'  \r\n"
        expect(group.locator("li").first).to_contain_text("Before restore")
        expect(group.locator("time")).to_have_count(4)
        page.set_viewport_size({"width": 320, "height": 844})
        page.get_by_role("button", name="Preview", exact=True).click()
        expect(dialog.get_by_label("Backup contents")).to_contain_text("Archived disabled file")
        expect(dialog.get_by_text("Re-enable this configuration before restoring.")).to_be_visible()
        expect(dialog.get_by_role("button", name="Confirm restore")).to_have_count(0)
        bounds = dialog.bounding_box()
        assert bounds and 0 <= bounds["x"] and bounds["x"] + bounds["width"] <= 320
        dialog.get_by_role("button", name="Cancel", exact=True).click()
        tool = page.locator(".backup-groups article").filter(has=page.get_by_role("heading", name="Tool preferences"))
        tool.get_by_role("button", name="Restore", exact=True).click()
        expect(dialog.get_by_text("The destination file will be recreated.")).to_be_visible()
        dialog.get_by_role("button", name="Confirm restore", exact=True).click()
        expect(page.locator("#message")).to_contain_text("Restored.")
        assert (root / ".config/tool/settings.ini").read_bytes() == b"[fixture]\r\noption = true\r\n"
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors and not external, (errors, external)
    print(f"PASS ({theme}): backup inventory, search, preview, confirm, disabled and missing recovery")


def check_editable_settings(browser, root, out):
    populate(root)
    ini = root / ".dotport" / "config.ini"
    ini.parent.mkdir(mode=0o700)
    initial = b"# settings fixture\n[unrelated]\noption = keep\n"
    ini.write_bytes(initial)
    with running_server(root) as url, browser.new_context(viewport={"width": 1440, "height": 900}) as context:
        page = context.new_page()
        errors, external = monitor(page, url)
        page.goto(url)

        def nav(name):
            return page.get_by_role("navigation", name="Primary").get_by_role("button", name=name, exact=True)

        def control(label):
            if label in ("Application theme", "Editor theme", "Editor engine", "Log level"):
                return page.get_by_role("combobox", name=label, exact=True)
            return page.get_by_label(label, exact=True)

        nav("Settings").click()
        for title in ("Appearance", "Editor", "Logging", "General"):
            expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
        app_theme = control("Application theme")
        save = page.get_by_role("button", name="Save Settings")
        expect(app_theme).to_have_value("light")
        expect(save).to_be_disabled()
        assert ini.read_bytes() == initial
        page.screenshot(path=out / "m07d-light-settings.png", animations="disabled", full_page=True)
        app_theme.select_option("dark")
        expect(page.get_by_text("Unsaved changes.", exact=True)).to_be_visible()
        expect(page.locator("html")).to_have_css("color-scheme", "light")
        page.once("dialog", lambda dialog: dialog.dismiss())
        nav("Help").click()
        expect(app_theme).to_have_value("dark")
        with page.expect_event("dialog") as refresh_dialog:
            page.once("dialog", lambda dialog: dialog.dismiss())
            page.get_by_role("button", name="Refresh", exact=True).click()
        assert "Discard unsaved settings" in refresh_dialog.value.message
        expect(app_theme).to_have_value("dark")
        page.get_by_role("button", name="Cancel", exact=True).click()
        expect(app_theme).to_have_value("light")
        expect(save).to_be_disabled()
        assert ini.read_bytes() == initial
        app_theme.select_option("dark")
        page.once("dialog", lambda dialog: dialog.accept())
        nav("Help").click()
        expect(page.get_by_role("heading", name="Help", exact=True)).to_be_visible()
        assert ini.read_bytes() == initial
        nav("Settings").click()

        app_theme.select_option("dark")
        control("Editor theme").select_option("light")
        control("Syntax highlighting").uncheck()
        rotation = control("Log rotation size (bytes)")
        rotation.fill("0")
        save.click()
        expect(page.get_by_role("alert")).to_contain_text("Enter a positive whole number")
        assert ini.read_bytes() == initial
        rotation.fill("2097152")
        control("Log level").select_option("WARNING")
        control("Persistent file logging").uncheck()
        control("Retained log backups").fill("7")
        save.click()
        expect(page.get_by_text("Settings saved.", exact=True)).to_be_visible()
        expect(page.locator("html")).to_have_css("color-scheme", "dark")
        expect(page.get_by_text("Restart DotPort to apply saved logging changes.", exact=False)).to_be_visible()
        assert b"option = keep" in ini.read_bytes()

        nav("Config Files").click()
        page.get_by_role("searchbox", name="Search configurations").fill("Git XDG preferences")
        row = page.locator(".catalog-file:visible")
        row.locator("summary").click()
        expect(row.locator(".cm-editor")).to_be_visible()
        expect(row.get_by_role("textbox")).to_have_css("color-scheme", "light")
        expect(row.locator("[class*='tok-']")).to_have_count(0)
        nav("Settings").click()
        control("Editor engine").select_option("native")
        save.click()
        expect(page.get_by_text("Settings saved.", exact=True)).to_be_visible()
        expect(page.locator("html")).to_have_attribute("data-editor-engine", "codemirror")
        expect(page.get_by_text("Reload this tab to apply the saved engine.", exact=False)).to_be_visible()
        with page.expect_navigation():
            page.get_by_role("button", name="Reload this tab", exact=True).click()
        expect(page.locator("html")).to_have_attribute("data-editor-engine", "native")
        page.get_by_role("searchbox", name="Search configurations").fill("Git XDG preferences")
        row.locator("summary").click()
        expect(row.locator("textarea")).to_be_visible()
        nav("Settings").click()
        expect(control("Editor engine")).to_have_value("native")
        expect(control("Log level")).to_have_value("WARNING")
        expect(page.get_by_text("Running log level: INFO.", exact=False)).to_be_visible()
        page.screenshot(path=out / "m07d-dark-settings.png", animations="disabled", full_page=True)
        page.set_viewport_size({"width": 320, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=out / "m07d-mobile-settings.png", animations="disabled", full_page=True)
        assert not errors and not external, (errors, external)

    with running_server(root) as url, browser.new_context() as context:
        page = context.new_page()
        page.goto(url)
        nav("Settings").click()
        expect(control("Application theme")).to_have_value("dark")
        expect(control("Editor theme")).to_have_value("light")
        expect(control("Editor engine")).to_have_value("native")
        expect(control("Syntax highlighting")).not_to_be_checked()
        expect(control("Persistent file logging")).not_to_be_checked()
        expect(control("Log rotation size (bytes)")).to_have_value("2097152")
        expect(control("Retained log backups")).to_have_value("7")
        expect(page.get_by_text("Running log level: WARNING.", exact=False)).to_be_visible()
        expect(page.get_by_text("Restart DotPort to apply saved logging changes.", exact=False)).to_have_count(0)
    print("PASS: editable Settings, validation, draft protection, live appearance, reload and restart persistence")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifacts", type=Path)
    parser.add_argument("--chrome", help="Use a system Chromium rather than Playwright Chromium")
    args = parser.parse_args()
    out = args.artifacts.resolve()
    if out == REPO or REPO in out.parents:
        parser.error("Use an artifact directory outside the repository")
    out.mkdir(mode=0o700, parents=True, exist_ok=True)

    with TemporaryDirectory(prefix="dotport-browser-") as folder, sync_playwright() as pw:
        browser_home = Path(folder) / "browser-home"
        browser_home.mkdir()
        browser = pw.chromium.launch(executable_path=args.chrome, env={
            "HOME": str(browser_home), "PATH": os.defpath, "LANG": "C.UTF-8",
            "XDG_CONFIG_HOME": str(browser_home / ".config"),
            "XDG_CACHE_HOME": str(browser_home / ".cache"),
        })
        legacy = b"[logging]\nlevel = DEBUG\n"
        try:
            for engine in ("codemirror", "native"):
                fixture = Path(folder) / engine
                populate(fixture)
                (fixture / ".gitconfig_local").unlink()
                (fixture / ".screenrc").unlink()
                (fixture / ".screenrc").mkdir()
                ini = fixture / ".dotport" / "config.ini"
                ini.parent.mkdir(mode=0o700)
                initial = legacy if engine == "codemirror" else legacy + b"[editor]\nengine = native\n"
                ini.write_bytes(initial)
                with running_server(fixture) as url, browser.new_context(
                        viewport={"width": 1440, "height": 900},
                        permissions=["clipboard-read", "clipboard-write"]) as context:
                    page = context.new_page()
                    page.set_default_timeout(5000)
                    check_browser(page, url, fixture, out, engine)
                assert ini.read_bytes() == initial
            light_editor = b"[editor]\ntheme = light\n"
            check_theme(browser, fixture, ini, legacy + light_editor, "light", "light", out)
            check_theme(browser, fixture, ini, legacy + b"[ui]\ntheme = dark\n" + light_editor
                        + b"syntax_highlighting = false\n", "dark", "light", out)
            check_theme(browser, fixture, ini, legacy + b"[ui]\ntheme = invalid\n[editor]\ntheme = invalid\n",
                        "light", "dark", out, warns=True)
            for failure in ("load", "initialize"):
                check_theme(browser, fixture, ini, legacy, "light", "dark", out, fallback=failure)
            check_cleanup(browser, fixture, ini, legacy)
            check_registration(browser, Path(folder) / "registry-codemirror", out, "codemirror", "light")
            check_registration(browser, Path(folder) / "registry-native", out, "native", "dark")
            for theme in ("light", "dark"):
                check_transfer_selection(browser, Path(folder) / f"transfer-{theme}", out, theme)
                check_backup_recovery(browser, Path(folder) / f"backups-{theme}", out, theme)
            check_import_registration(browser, Path(folder) / "portable-registration")
            check_editable_settings(browser, Path(folder) / "editable-settings", out)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
