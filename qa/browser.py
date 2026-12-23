"""M04E browser acceptance using Playwright (development-only dependency)."""

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from dotport import ConfigStore
from dotport.app_config import load_app_config
from dotport.catalog import targets
from dotport.server import DotPortServer
from dotport.version import __version__

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))
from qa_fixtures import CONTENTS, populate


NAV_ITEMS = ["Configurations", "Backups", "Transfer", "Settings", "Help"]


def monitor(page, url):
    errors, external = [], []
    def console_error(message):
        if message.type == "error":
            errors.append((message.location["url"], message.text))

    page.on("console", console_error)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: external.append(request.url)
            if not request.url.startswith(url + "/") and not request.url.startswith("blob:") else None)
    return errors, external


def check_browser(page, url, root, out):
    errors, external = monitor(page, url)
    page.emulate_media(color_scheme="dark")
    response = page.goto(url)
    assert 'data-theme="light" data-editor-theme="dark"' in response.text()
    expect(page.locator("html")).to_have_css("color-scheme", "light")
    expect(page.get_by_text(f"v{__version__}", exact=True)).to_be_visible()
    expect(page.get_by_text("Your environment. Everywhere.", exact=True)).to_be_visible()
    nav = page.get_by_role("navigation", name="Primary")
    expect(nav.get_by_role("button")).to_have_text(NAV_ITEMS)

    page.keyboard.press("Tab")
    expect(page.get_by_role("link", name="Skip to content")).to_be_focused()
    page.keyboard.press("Tab")
    expect(nav.get_by_role("button", name="Configurations")).to_be_focused()
    page.keyboard.press("Tab")
    expect(nav.get_by_role("button", name="Backups")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Backups", exact=True)).to_be_visible()
    expect(page.locator("#panel")).to_be_focused()
    nav.get_by_role("button", name="Configurations").click()
    search = page.get_by_role("searchbox", name="Search configurations")
    categories = page.locator(".catalog-category")
    expect(categories.locator("h2")).to_have_text(
        ["Shell", "Development tools", "Editors", "AI tools"])
    expect(page.locator(".catalog-category[open]")).to_have_count(0)

    def shot(name):
        page.screenshot(path=out / f"{name}.png", animations="disabled", full_page=True)

    expect(categories.locator(".category-tools")).to_have_text(
        ["Aliases · Bash", "Git · Vim · Screen", "VS Code", "Codex · Claude Code"])
    expect(categories.locator(".catalog-count")).to_have_text(
        ["4 of 4 files found", "4 of 6 files found", "2 of 2 files found", "2 of 2 files found"])
    shot("01-light-configurations")
    development = categories.filter(has=page.get_by_role("heading", name="Development tools"))
    development.locator(":scope > summary").click()
    expect(development.locator("h3")).to_have_text(["Git", "Vim", "Screen"])
    git = development.locator(".catalog-tool").filter(
        has=page.get_by_role("heading", name="Git", exact=True))
    expect(git).to_have_count(1)
    expect(git.locator("summary .badge:visible")).to_have_text(["present", "present"])
    missing_group = git.locator(".catalog-missing")
    expect(missing_group).to_have_js_property("open", False)
    expect(missing_group.locator("summary").first).to_have_text("Missing configurations (1)")
    expect(git.get_by_text("Local Git overrides", exact=True)).to_be_hidden()
    expect(git.locator("textarea")).to_have_count(0)
    expect(development.get_by_text("unsupported", exact=True)).to_be_visible()
    shot("02-missing-configurations-collapsed")
    search.fill("Git")
    expect(page.locator(".catalog-category:visible")).to_have_count(1)
    expect(page.locator(".catalog-tool:visible")).to_have_count(1)
    expect(git.locator("summary strong")).to_have_text([
        "Git preferences", "Git XDG preferences", "Local Git overrides"])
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
    expect(page.get_by_text("No matching configurations.")).to_be_visible()

    catalog = targets()
    for key, item in catalog.items():
        if key in {"git-local", "screen"}:
            continue
        # Include the root and use exact path text to distinguish similar files.
        search.fill(str(root / item.path))
        row = page.locator(".catalog-file").filter(
            has=page.locator("summary").get_by_text(str(root / item.path), exact=True))
        row.locator("summary").click()
        expect(row.get_by_role("textbox")).to_have_value(CONTENTS[key].replace("\r\n", "\n"))
        row.locator("summary").click()

    search.fill("Git XDG preferences")
    row = git.locator(".catalog-file:visible")
    row.locator("summary").click()
    editor = row.get_by_role("textbox")
    expect(editor).to_have_css("color-scheme", "dark")
    expect(editor).to_have_css("caret-color", "rgb(233, 237, 242)")
    editor.fill("[core]\n editor = vim\n")
    shot("05-light-app-dark-editor")
    page.set_viewport_size({"width": 320, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    expect(editor).to_be_visible()
    page.set_viewport_size({"width": 1440, "height": 900})
    search.fill("aliases")
    search.fill("Git XDG preferences")
    expect(editor).to_have_value("[core]\n editor = vim\n")
    def dismiss_draft(dialog):
        assert "Discard unsaved" in dialog.message
        dialog.dismiss()

    page.once("dialog", dismiss_draft)
    nav.get_by_role("button", name="Settings").click()
    expect(editor).to_have_value("[core]\n editor = vim\n")
    row.get_by_role("button", name="Save", exact=True).click()
    expect(page.locator("#message")).to_contain_text("Saved. Backup:")
    assert (root / catalog["git-xdg"].path).read_text() == "[core]\n editor = vim\n"
    assert (root / catalog["git"].path).read_text() == CONTENTS["git"]
    (root / catalog["git-xdg"].path).write_text("# external update\n")
    editor.fill("# stale draft\n")
    row.get_by_role("button", name="Save", exact=True).click()
    expect(page.locator("#message")).to_contain_text("changed")
    assert (root / catalog["git-xdg"].path).read_text() == "# external update\n"
    # Chromium reports the intentionally rejected stale save as a resource error.
    errors.remove((url + "/api/save", "Failed to load resource: the server responded with a status of 400 (Bad Request)"))
    editor.fill("[core]\n editor = vim\n")

    search.fill("Local Git overrides")
    missing = page.locator(".catalog-file:visible")
    missing.locator("summary").click()
    expect(missing.locator("textarea")).to_have_count(0)
    assert not (root / catalog["git-local"].path).exists()
    missing.get_by_role("button", name="Create file").click()
    expect(missing.locator("summary .badge")).to_have_text("present")
    expect(missing_group).to_be_hidden()
    expect(missing.get_by_role("textbox")).to_have_value("")
    assert (root / catalog["git-local"].path).read_bytes() == b""

    search.fill("Shared aliases")
    alias = page.locator(".catalog-file:visible")
    alias.locator("summary").click()
    edited_aliases = "alias greet='echo café'  \n\t# 保持\n"
    alias.get_by_role("textbox").fill(edited_aliases)
    alias.get_by_role("button", name="Save", exact=True).click()
    expect(page.locator("#message")).to_contain_text("Saved. Backup:")
    alias_path = root / catalog["alias"].path
    assert alias_path.read_bytes() == edited_aliases.replace("\n", "\r\n").encode()
    alias_path.write_bytes(CONTENTS["alias"].encode())

    search.fill("Screen")
    unsupported = page.locator(".catalog-file:visible")
    unsupported.locator("summary").click()
    expect(unsupported.get_by_text("This path does not resolve to a supported user-owned file.")).to_be_visible()
    expect(unsupported.get_by_role("textbox")).to_have_count(0)

    search.fill("")
    expect(development).to_have_js_property("open", True)
    nav.get_by_role("button", name="Backups").click()
    expect(page.get_by_role("button", name="Restore", exact=True).first).to_be_visible()
    shot("06-backups")

    nav.get_by_role("button", name="Transfer").click()
    transfer = page.get_by_role("navigation", name="Transfer views")
    expect(transfer.get_by_role("button")).to_have_text(["Export", "Import"])
    expect(transfer.get_by_role("button", name="Export")).to_have_attribute("aria-current", "page")
    expect(page.get_by_role("heading", name="Export environment")).to_be_visible()
    shot("07-transfer-export")
    page.get_by_role("checkbox", name="Shared aliases (alias) · present", exact=True).check()
    page.get_by_role("button", name="Review selected files").click()
    with page.expect_download() as download:
        page.get_by_role("button", name="Download ZIP").click()
    bundle = download.value.path().read_bytes()
    (root / catalog["alias"].path).write_text("# local change before import\n")
    transfer.get_by_role("button", name="Import").click()
    expect(transfer.get_by_role("button", name="Import")).to_have_attribute("aria-current", "page")
    page.get_by_label("DotPort archive or JSON manifest").set_input_files(
        {"name": "fixture.zip", "mimeType": "application/zip", "buffer": bundle})
    page.get_by_role("button", name="Preview import").click()
    expect(page.get_by_role("cell", name="replace", exact=True)).to_be_visible()
    shot("08-transfer-import")
    page.get_by_role("checkbox", name="alias", exact=True).check()
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="Apply selected configurations").click()
    expect(page.get_by_text("Selected configurations applied.")).to_be_visible()
    assert (root / catalog["alias"].path).read_bytes() == CONTENTS["alias"].encode()

    nav.get_by_role("button", name="Settings").click()
    expect(page.get_by_text(str(root / ".dotport/config.ini"), exact=True)).to_be_visible()
    expect(page.get_by_text(str(root / ".dotport/dotport.log"), exact=True)).to_be_visible()
    expect(page.get_by_text("light", exact=True)).to_be_visible()
    expect(page.get_by_text("DEBUG", exact=True)).to_be_visible()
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
        nav.get_by_role("button", name="Configurations").click()
        expect(page.get_by_text(f"v{__version__}", exact=True)).to_be_visible()
        expect(page.get_by_text("Your environment. Everywhere.", exact=True)).to_be_visible()
    shot("11-mobile-configurations")
    assert not errors, errors
    assert not external, external
    print("PASS: branding, navigation, keyboard, catalog, drafts, revision checks, backups, "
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


def check_theme(browser, root, ini, data, app_theme, editor_theme, out, *, warns=False):
    ini.write_bytes(data)
    config = load_app_config(root, initialize=True)
    assert (config.theme, config.editor_theme) == (app_theme, editor_theme)
    assert bool(config.warning) == warns
    with running_server(root) as url, browser.new_context(viewport={"width": 1440, "height": 900}) as context:
        page = context.new_page()
        errors, external = monitor(page, url)
        page.emulate_media(color_scheme="light")
        response = page.goto(url)
        assert f'data-theme="{app_theme}" data-editor-theme="{editor_theme}"' in response.text()
        expect(page.locator("html")).to_have_css("color-scheme", app_theme)
        page.get_by_role("searchbox", name="Search configurations").fill("Git XDG preferences")
        row = page.locator(".catalog-file:visible")
        row.locator("summary").click()
        editor = row.get_by_role("textbox")
        expect(editor).to_have_css("color-scheme", editor_theme)
        if app_theme == editor_theme == "light" and not warns:
            page.screenshot(path=out / "12-light-app-light-editor.png", animations="disabled")
        page.get_by_role("button", name="Settings", exact=True).click()
        expect(page.locator(".preferences > div").filter(has_text="Application theme")
               .locator("dd")).to_have_text(app_theme)
        expect(page.locator(".preferences > div").filter(has_text="Editor theme")
               .locator("dd")).to_have_text(editor_theme)
        assert not errors, errors
        assert not external, external
    assert ini.read_bytes() == data
    print(f"PASS: {app_theme} application and {editor_theme} editor; existing INI preserved")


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
        root = Path(folder) / "fixtures"
        populate(root)
        (root / ".gitconfig_local").unlink()
        (root / ".screenrc").unlink()
        (root / ".screenrc").mkdir()
        browser_home = Path(folder) / "browser-home"
        browser_home.mkdir()
        browser = pw.chromium.launch(executable_path=args.chrome, env={
            "HOME": str(browser_home), "PATH": os.defpath, "LANG": "C.UTF-8",
            "XDG_CONFIG_HOME": str(browser_home / ".config"),
            "XDG_CACHE_HOME": str(browser_home / ".cache"),
        })
        ini = root / ".dotport" / "config.ini"
        ini.parent.mkdir(mode=0o700)
        legacy = b"[logging]\nlevel = DEBUG\n"
        ini.write_bytes(legacy)
        try:
            with running_server(root) as url, browser.new_context(viewport={"width": 1440, "height": 900}) as context:
                page = context.new_page()
                page.set_default_timeout(5000)
                check_browser(page, url, root, out)
            assert ini.read_bytes() == legacy
            light_editor = b"[editor]\ntheme = light\n"
            check_theme(browser, root, ini, legacy + light_editor, "light", "light", out)
            check_theme(browser, root, ini, legacy + b"[ui]\ntheme = dark\n" + light_editor,
                        "dark", "light", out)
            check_theme(browser, root, ini, legacy + b"[ui]\ntheme = invalid\n[editor]\ntheme = invalid\n",
                        "light", "dark", out, warns=True)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
