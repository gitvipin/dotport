"""M03 browser acceptance using Playwright (development-only dependency)."""

import argparse
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from dotport import ConfigStore
from dotport.catalog import targets
from dotport.server import DotPortServer

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))
from qa_fixtures import CONTENTS, populate


def check_browser(page, url, root, out):
    errors, external = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: external.append(request.url)
            if not request.url.startswith(url + "/") else None)
    page.goto(url)
    search = page.get_by_role("searchbox", name="Search configurations")
    categories = page.locator(".catalog-category")
    expect(categories.locator("h2")).to_have_text(
        ["Shell", "Development tools", "Editors", "AI tools"])
    expect(page.locator(".catalog-category[open]")).to_have_count(0)

    def shot(name):
        page.screenshot(path=out / f"{name}.png", animations="disabled")

    shot("01-categories")
    development = categories.filter(has=page.get_by_role("heading", name="Development tools"))
    development.locator(":scope > summary").click()
    expect(development.locator("h3")).to_have_text(["Git", "Vim", "Screen"])
    git = development.locator(".catalog-tool").filter(
        has=page.get_by_role("heading", name="Git", exact=True))
    expect(git).to_have_count(1)
    expect(git.locator("summary .badge")).to_have_text(["present", "present", "missing"])
    expect(development.get_by_text("unsupported", exact=True)).to_be_visible()
    shot("02-development-tools")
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
    editor.fill("[core]\n editor = vim\n")
    shot("05-individual-edit")
    search.fill("aliases")
    search.fill("Git XDG preferences")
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
    editor.fill("[core]\n editor = vim\n")

    search.fill("Local Git overrides")
    missing = page.locator(".catalog-file:visible")
    missing.locator("summary").click()
    expect(missing.get_by_role("textbox")).to_have_value("")
    assert not (root / catalog["git-local"].path).exists()
    missing.get_by_role("button", name="Create file").click()
    expect(missing.locator("summary .badge")).to_have_text("present")
    assert (root / catalog["git-local"].path).read_bytes() == b""

    search.fill("Screen")
    unsupported = page.locator(".catalog-file:visible")
    unsupported.locator("summary").click()
    expect(unsupported.get_by_text("This path does not resolve to a supported user-owned file.")).to_be_visible()
    expect(unsupported.get_by_role("textbox")).to_have_count(0)

    search.fill("")
    expect(development).to_have_js_property("open", True)
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors, errors
    assert not external, external
    print("PASS: categories and unique tools, search, file viewing and editing, "
          "draft retention, stale write protection, missing and unsupported files, mobile layout")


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
        with DotPortServer(ConfigStore(root), 0) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                context = browser.new_context(viewport={"width": 1440, "height": 900})
                page = context.new_page()
                page.set_default_timeout(5000)
                check_browser(page, server.origin, root, out)
            finally:
                browser.close()
                server.shutdown()
                worker.join()


if __name__ == "__main__":
    main()
