"use strict";

const panel = document.querySelector("#panel");
const navigation = document.querySelector("#navigation");
const message = document.querySelector("#message");
let status;
let page = "Configurations";
let transferView = "Export";
let generation = 0;
const drafts = new Set();
const activeEditors = new Set();

function element(tag, content, className) {
  const node = document.createElement(tag);
  if (content !== undefined) node.textContent = content;
  if (className) node.className = className;
  return node;
}

const iconPaths = {
  Configurations: "M4 7h16M4 12h16M4 17h16M8 5v4m8 1v4m-6 1v4",
  Backups: "M3 12a9 9 0 1 0 3-7M3 4v6h6m3-3v5l3 2",
  Transfer: "M3 8h17l-4-4m5 12H4l4 4",
  Settings: "M4 7h16M4 17h16M8 4v6m8 4v6",
  Help: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20ZM9 9a3 3 0 1 1 4 3c-1 .5-1 1-1 2m0 3h.01",
  Shell: "M3 5h18v14H3zM7 9l3 3-3 3m6 0h4",
  "Development tools": "m8 6-6 6 6 6m8-12 6 6-6 6m-2-15-4 18",
  Editors: "M3 4h18v16H3zM3 8h18m-13 4h8m-8 4h5",
  "AI tools": "M12 2l2.5 7.5L22 12l-7.5 2.5L12 22l-2.5-7.5L2 12l7.5-2.5z",
};

function icon(name) {
  const namespace = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(namespace, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.classList.add("icon");
  const path = document.createElementNS(namespace, "path");
  path.setAttribute("d", iconPaths[name]);
  svg.append(path);
  return svg;
}

function notice(content, error = false) {
  message.textContent = content;
  message.hidden = !content;
  message.classList.toggle("error", error);
}

async function api(path, data, download = false) {
  const options = data === undefined ? {} : {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-DotPort-CSRF": status.csrf},
    body: JSON.stringify(data),
  };
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("Cannot reach DotPort. Open the exact loopback URL printed by the running CLI, then refresh.");
  }
  if (download && response.ok && response.headers.get("Content-Type") === "application/zip") {
    return response.blob();
  }
  if (!response.headers.get("Content-Type")?.includes("application/json")) {
    throw new Error("DotPort did not return a valid API response. Verify the loopback URL and refresh.");
  }
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Request failed");
  return result;
}

function button(label, action, primary = false) {
  const item = element("button", label, primary ? "primary" : "");
  item.type = "button";
  item.addEventListener("click", async () => {
    item.disabled = true;
    notice("");
    try {
      await action();
    } catch (error) {
      notice(error.message, true);
    } finally {
      item.disabled = false;
    }
  });
  return item;
}

function heading(title, detail) {
  const titleNode = element(page === "Transfer" && title !== "Transfer" ? "h2" : "h1", title);
  panel.append(titleNode, element("p", detail));
}

function card(title) {
  const node = element("article", undefined, "card");
  node.append(element("h2", title));
  return node;
}

function saved(result, verb) {
  notice(result.backup ? `${verb}. Backup: ${result.backup}` : `${verb}. No additional backup created.`);
}

const readable = item => ["present", "symlink"].includes(item.status);

async function configuration(item, node, currentGeneration, updateListing, current, approvedDestination) {
  try {
    current ??= await api(`/api/config/${item.id}`);
    if (generation !== currentGeneration) return;
    function syncListing() {
      item.status = approvedDestination && current.status === "symlink" ? "approval-required" : current.status;
      item.destination = current.destination;
      updateListing(current.status);
    }
    syncListing();
    if (current.destination) {
      const destination = element("p", "Resolved destination: ");
      destination.append(element("code", current.destination));
      node.append(destination);
    }
    if (current.status === "approval-required") {
      node.append(button("Approve and open", async () => {
        if (!confirm(`Allow DotPort to read and manage this exact destination for this editor?\n${current.destination}`)) return;
        const approved = await api("/api/open", {id: item.id, approved_destination: current.destination});
        if (generation !== currentGeneration) return;
        node.replaceChildren();
        await configuration(item, node, currentGeneration, updateListing, approved, current.destination);
      }));
      return;
    }
    if (!readable(current) && current.status !== "missing") {
      const explanation = {
        broken: "The link destination is missing. Repair the link outside DotPort, then refresh.",
        circular: "The link chain is circular or exceeds the supported depth.",
        unsupported: "This path does not resolve to a supported user-owned file.",
      };
      node.append(element("p", explanation[current.status]));
      return;
    }
    function request(route, extra) {
      return api(route, {id: item.id, revision: current.revision, expected_path: current.path,
        approved_destination: approvedDestination, ...extra});
    }
    if (current.status === "missing") {
      const actions = element("div", undefined, "bar");
      async function create(route, extra) {
        const result = await request(route, extra);
        if (generation !== currentGeneration) return;
        node.replaceChildren();
        const editor = await configuration(item, node, currentGeneration, updateListing, result, approvedDestination);
        if (generation !== currentGeneration) return;
        editor?.focus();
        saved(result, "File created");
      }
      actions.append(button("Create file", () => create("/api/save", {content: ""}), true));
      if (item.template) actions.append(button("Create from template", () => create("/api/template")));
      node.append(element("p", "This file does not exist yet."), actions);
      return;
    }
    const host = element("div", undefined, "editor-host");
    node.append(host);
    let baseline = current.content.replace(/\r\n?/g, "\n");
    function trackDraft(text) {
      if (text === baseline) drafts.delete(item.id);
      else drafts.add(item.id);
    }
    const syntax = item.syntax === "jsonc" ? "json" : item.syntax;
    const editor = await createEditor(host, {
      text: baseline,
      label: item.label,
      language: ["shell", "ini", "json", "toml"].includes(syntax) ? syntax : undefined,
      onChange: trackDraft,
    });
    if (generation !== currentGeneration) {
      editor.destroy();
      return;
    }
    activeEditors.add(editor);
    function update(result) {
      current = result;
      syncListing();
      baseline = current.content.replace(/\r\n?/g, "\n");
      trackDraft(editor.getText());
    }
    const actions = element("div", undefined, "bar");
    const saveButton = button("Save", async () => {
      if (editor.getText() === baseline) {
        notice("No change.");
        return;
      }
      const crlf = current.content.includes("\r\n") && !current.content.replaceAll("\r\n", "").includes("\n");
      const submitted = crlf ? editor.getText().replaceAll("\n", "\r\n") : editor.getText();
      const result = await request("/api/save", {content: submitted});
      if (generation !== currentGeneration) return;
      update(result);
      saved(result, "Saved");
    }, true);
    const backupButton = button("Back up on-disk file", async () => {
      saved(await request("/api/backup"), "Backup created");
    });
    actions.append(saveButton, backupButton);
    if (item.template) actions.append(button("Load template", async () => {
      if (!confirm("Replace this configuration with the example? Existing contents will be backed up.")) return;
      const draft = editor.getText();
      if (draft !== baseline && !confirm("Discard the unsaved edit?")) return;
      const result = await request("/api/template");
      if (generation !== currentGeneration) return;
      if (editor.getText() === draft) editor.setText(result.content.replace(/\r\n?/g, "\n"));
      update(result);
      saved(result, "Template loaded");
    }));
    node.append(actions);
    return editor;
  } catch (error) {
    if (generation === currentGeneration) node.append(element("p", error.message));
  }
}

function configurationBrowser(currentGeneration) {
  heading("Configurations", "Find and edit your local tool settings.");
  const searchLabel = element("label", "Search configurations");
  const search = element("input", undefined, "catalog-search");
  search.type = "search";
  search.placeholder = "Category, tool, file name or path";
  searchLabel.htmlFor = search.id = "catalog-search";
  const results = element("div");
  const empty = element("p", "No matching configurations.");
  empty.setAttribute("role", "status");
  empty.hidden = true;
  panel.append(searchLabel, search, results, empty);

  const found = item => readable(item) || item.status === "approval-required";
  const categories = new Map();
  for (const item of status.targets) {
    if (!categories.has(item.browser_category)) categories.set(item.browser_category, new Map());
    const tools = categories.get(item.browser_category);
    if (!tools.has(item.tool)) tools.set(item.tool, []);
    tools.get(item.tool).push(item);
  }

  const groups = [];
  for (const [category, tools] of categories) {
    const section = element("details", undefined, "card catalog-category");
    const summary = element("summary");
    const count = element("span", undefined, "catalog-count");
    const description = element("div", undefined, "category-description");
    description.append(element("h2", category), element("span", [...tools.keys()].join(" · "), "category-tools"));
    summary.append(icon(category), description, count);
    section.append(summary);
    results.append(section);

    const items = [...tools.values()].flat();
    const updateCount = () => {
      count.textContent = `${items.filter(found).length} of ${items.length} files found`;
    };
    updateCount();
    const toolRows = [];
    const orderedTools = [...tools].sort(([, a], [, b]) => Number(b.some(found)) - Number(a.some(found)));
    for (const [tool, files] of orderedTools) {
      const node = element("section", undefined, "catalog-tool");
      node.append(element("h3", tool));
      section.append(node);
      const listed = element("div");
      const missing = element("details", undefined, "catalog-missing");
      const missingLabel = element("summary");
      const missingFiles = element("div");
      missing.append(missingLabel, missingFiles);
      node.append(listed, missing);
      const rows = [];
      function updateMissing() {
        const count = [...missingFiles.children].filter(file => !file.hidden).length;
        missing.hidden = !count;
        missingLabel.textContent = `Missing configurations (${count})`;
      }
      for (const item of [...files].sort((a, b) => Number(found(b)) - Number(found(a)))) {
        const file = element("details", undefined, "catalog-file");
        const title = element("summary");
        const badge = element("span");
        const updateListing = (fileStatus = item.status) => {
          badge.textContent = fileStatus;
          badge.className = `badge ${fileStatus}`;
          const destination = item.status === "missing" ? missingFiles : listed;
          if (file.parentNode !== destination) destination.append(file);
          updateMissing();
          updateCount();
        };
        updateListing();
        title.append(element("strong", item.label), badge, element("code", item.path));
        file.append(title);
        const editor = element("div", undefined, "catalog-editor");
        file.append(editor);
        function openEditor() {
          if (!file.open) return;
          file.removeEventListener("toggle", openEditor);
          configuration(item, editor, currentGeneration, updateListing);
        }
        file.addEventListener("toggle", openEditor);
        rows.push({file, fields: [category, tool, item.label, item.path, item.id]
          .map(value => value.toLowerCase())});
      }
      toolRows.push({node, rows, listed, missing, updateMissing, wasOpen: false});
    }
    groups.push({section, toolRows, wasOpen: false});
  }

  let searching = false;
  search.addEventListener("input", () => {
    const query = search.value.trim().toLowerCase();
    let matched = false;
    for (const group of groups) {
      const {section, toolRows} = group;
      if (query && !searching) group.wasOpen = section.open;
      for (const tool of toolRows) {
        const {node, rows, listed, missing, updateMissing} = tool;
        if (query && !searching) tool.wasOpen = missing.open;
        for (const {file, fields} of rows) {
          file.hidden = Boolean(query) && !fields.some(value => value.includes(query));
        }
        updateMissing();
        if (query) missing.open = !missing.hidden && [...listed.children].every(file => file.hidden);
        else if (searching) missing.open = tool.wasOpen;
        node.hidden = rows.every(({file}) => file.hidden);
      }
      section.hidden = toolRows.every(({node}) => node.hidden);
      if (query) section.open = !section.hidden;
      else if (searching) section.open = group.wasOpen;
      matched ||= !section.hidden;
    }
    empty.hidden = matched;
    searching = Boolean(query);
  });
}

async function history(currentGeneration) {
  heading("Backups", "Restore an earlier version or undo a file created by DotPort.");
  const {backups} = await api("/api/backups");
  if (generation !== currentGeneration) return;
  if (!backups.length) panel.append(element("p", "No backups yet."));
  for (const record of backups) {
    const node = card(record.target || "Unreadable backup");
    node.append(element("p", `${new Date(record.time * 1000).toLocaleString()} · ${record.kind}`),
                element("code", record.id));
    if (record.destination) node.append(element("code", record.destination));
    const item = status.targets.find(entry => entry.path === `${status.root.replace(/\/$/, "")}/${record.target}`);
    if (item) {
      const actions = element("div", undefined, "bar");
      actions.append(button(record.kind === "created" ? "Undo creation" : "Restore", async () => {
        const latest = (await api("/api/status")).targets.find(entry => entry.id === item.id);
        const destination = record.destination ? ` at ${record.destination}` : "";
        if (record.destination && latest.destination !== record.destination) {
          throw new Error("The link no longer points to the destination in this backup.");
        }
        if (!confirm(`Restore ${item.label}${destination} from this backup?`)) return;
        const result = await api("/api/restore", {id: item.id, backup: record.id, expected_path: item.path,
          approved_destination: record.destination || undefined});
        if (generation !== currentGeneration) return;
        await refresh();
        saved(result, "Restored");
      }));
      node.append(actions);
    }
    panel.append(node);
  }
}

function checkbox(label, disabled = false) {
  const row = element("label", undefined, "option");
  const input = element("input");
  input.type = "checkbox";
  input.disabled = disabled;
  row.append(input, ` ${label}`);
  return {row, input};
}

function confirmDestination(id, path, verb) {
  return confirm(`Allow DotPort to ${verb} through the ${id} link?\n\nResolved destination:\n${path}`);
}

function exportPage() {
  heading("Export environment", "Select the settings you want to take to another machine.");
  panel.append(element("p", "ZIP archives are not encrypted. Credential detection is best-effort. Review file contents before sharing; embedded paths are preserved and may need adjustment."));
  const details = element("section");
  const count = element("p");
  count.setAttribute("aria-live", "polite");
  const choices = [];
  const groups = [];
  const approvals = {};
  let selectionRevision = 0;

  function update() {
    selectionRevision++;
    details.replaceChildren();
    for (const {input, group} of groups) {
      const eligible = group.filter(choice => !choice.input.disabled);
      const checked = eligible.filter(choice => choice.input.checked).length;
      input.disabled = !eligible.length;
      input.checked = checked > 0 && checked === eligible.length;
      input.indeterminate = checked > 0 && checked < eligible.length;
    }
    count.textContent = `${choices.filter(choice => choice.input.checked).length} selected`;
  }

  const grid = element("div", undefined, "grid");
  for (const category of new Set(status.targets.map(item => item.category))) {
    const node = card(category);
    const all = checkbox(`Select available ${category} files`);
    const group = [];
    groups.push({input: all.input, group});
    all.input.addEventListener("change", () => {
      for (const choice of group) {
        if (!choice.input.disabled) choice.input.checked = all.input.checked;
      }
      update();
    });
    node.append(all.row);
    for (const item of status.targets.filter(item => item.category === category)) {
      const choice = checkbox(`${item.label} (${item.id}) · ${item.status}`, !readable(item));
      choice.id = item.id;
      choice.input.addEventListener("change", update);
      group.push(choice);
      choices.push(choice);
      node.append(choice.row);
      if (item.status === "approval-required") {
        node.append(button(`Approve ${item.id} destination`, async () => {
          if (!confirmDestination(item.id, item.destination, "read")) return;
          approvals[item.id] = item.destination;
          choice.input.disabled = false;
          choice.row.lastChild.textContent = ` ${item.label} (${item.id}) · approved`;
          update();
        }));
      }
    }
    grid.append(node);
  }

  panel.append(grid, count, button("Review selected files", async () => {
    const ids = choices.filter(choice => choice.input.checked).map(choice => choice.id);
    if (!ids.length) throw new Error("Select at least one configuration.");
    const selectedApprovals = Object.fromEntries(ids.filter(id => approvals[id]).map(id => [id, approvals[id]]));
    const request = {ids, approvals: selectedApprovals};
    const version = selectionRevision;
    details.replaceChildren();
    const reviewed = await api("/api/export/review", request);
    if (version !== selectionRevision) return;
    for (const item of reviewed.items) {
      const file = element("details");
      file.append(element("summary", `${item.id} · ${item.destination || item.path}`));
      if (item.warning) file.append(element("p", item.warning));
      file.append(element("pre", item.content, "file-preview"));
      details.append(file);
    }
    details.append(button("Download ZIP", async () => {
      const blob = await api("/api/export/zip", {...request, review: reviewed.review}, true);
      if (version !== selectionRevision) return;
      const url = URL.createObjectURL(blob);
      const link = element("a");
      link.href = url;
      link.download = "dotport-environment.zip";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      notice("ZIP downloaded. Keep it private and review it before sharing.");
    }, true));
  }), details);
  update();
}

function encodeUpload(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener("load", () => resolve(reader.result.split(",", 2)[1]));
    reader.addEventListener("error", () => reject(new Error("Could not read the selected file.")));
    reader.readAsDataURL(file);
  });
}

function importPage() {
  heading("Import environment", "Choose a DotPort ZIP or legacy dotport.json, preview the destination, and select what to apply.");
  const input = element("input");
  input.type = "file";
  input.accept = ".zip,.json,application/zip,application/json";
  input.setAttribute("aria-label", "DotPort archive or JSON manifest");
  const drop = element("div", undefined, "card drop-zone");
  const filename = element("p", "Select or drop one file here.");
  const preview = element("div");
  let file;
  let revision = 0;
  let upload;
  let approvals = {};

  function select(next) {
    file = next;
    upload = undefined;
    approvals = {};
    revision++;
    filename.textContent = file ? file.name : "Select or drop one file here.";
    preview.replaceChildren();
  }

  async function showPreview() {
    const current = ++revision;
    preview.replaceChildren();
    const kind = file?.name.toLowerCase().split(".").pop();
    if (!["zip", "json"].includes(kind)) throw new Error("Select a .zip archive or .json manifest.");
    if (file.size > 8 * 1024 * 1024 + (kind === "zip" ? 65536 : 0)) {
      throw new Error("The selected file exceeds the import size limit.");
    }
    const encoded = upload ?? await encodeUpload(file);
    if (current !== revision) return;
    upload = encoded;
    const request = {upload, kind, approvals: {...approvals}};
    const {plan} = await api("/api/import/preview", request);
    if (current !== revision) return;
    const scroll = element("div", undefined, "table-scroll");
    const table = element("table");
    const head = table.createTHead().insertRow();
    for (const title of ["Apply", "Configuration / target", "Current status", "Proposed action"]) {
      const column = element("th", title);
      column.scope = "col";
      head.append(column);
    }
    const choices = [];
    const body = table.createTBody();
    for (const item of plan) {
      const row = body.insertRow();
      const choice = checkbox(item.id, ["blocked", "unchanged"].includes(item.action));
      row.insertCell().append(choice.row);
      choices.push({id: item.id, input: choice.input});
      const target = row.insertCell();
      target.append(element("code", item.path));
      if (item.destination && item.destination !== item.path) {
        target.append(element("div", `→ ${item.destination}`));
      }
      row.insertCell().textContent = item.status;
      const action = row.insertCell();
      action.append(element("strong", item.action));
      if (item.reason) action.append(element("div", item.reason));
      if (item.status === "approval-required" && item.destination) {
        action.append(button(`Approve ${item.id} destination`, async () => {
          if (!confirmDestination(item.id, item.destination, "read and write")) return;
          approvals[item.id] = item.destination;
          await showPreview();
        }));
      }
    }
    scroll.append(table);
    preview.append(scroll, button("Apply selected configurations", async () => {
      const selected = choices.filter(choice => choice.input.checked).map(choice => choice.id);
      if (!selected.length) throw new Error("Select at least one configuration to apply.");
      if (!confirm(`Apply ${selected.length} selected configuration(s)? Replaced files will be backed up.`)) return;
      const applied = await api("/api/import/apply", {...request, plan, selected});
      if (current !== revision) return;
      preview.replaceChildren();
      const results = card("Import results");
      for (const result of applied.results) {
        const backup = result.backup ? ` · Backup: ${result.backup}` : "";
        const error = result.error ? ` · ${result.error}` : "";
        results.append(element("p", `${result.id}: ${result.action}${backup}${error}`));
      }
      preview.append(results);
      const failed = applied.results.some(result => result.action === "failed");
      notice(failed ? "Some items failed. Review the results and preview again before retrying." : "Selected configurations applied.", failed);
    }, true));
  }

  input.addEventListener("change", () => select(input.files[0]));
  drop.addEventListener("dragover", event => event.preventDefault());
  drop.addEventListener("drop", event => {
    event.preventDefault();
    if (event.dataTransfer.files.length !== 1) {
      notice("Drop one archive or manifest at a time.", true);
      return;
    }
    input.value = "";
    select(event.dataTransfer.files[0]);
  });
  drop.append(filename, input, button("Preview import", showPreview));
  panel.append(drop, preview);
}

async function settings(currentGeneration) {
  heading("Settings", "Application preferences for this workspace.");
  const logs = await api("/api/settings");
  if (generation !== currentGeneration) return;
  const stateDir = `${status.root.replace(/\/$/, "")}/.dotport`;
  const rows = [
    ["Application version", `v${status.version}`],
    ["Configuration root", status.root],
    ["Application configuration", `${stateDir}/config.ini`],
    ["Application theme", document.documentElement.dataset.theme],
    ["Editor theme", document.documentElement.dataset.editorTheme],
    ["Editor engine", document.documentElement.dataset.editorEngine],
    ["Syntax highlighting", document.documentElement.dataset.editorEngine === "native"
      ? "Not available in native editor"
      : document.documentElement.dataset.syntaxHighlighting === "true" ? "Enabled" : "Disabled"],
    ["Log location", `${stateDir}/dotport.log`],
    ["Log level", logs.log_level],
    ["File logging preference", logs.file_logging ? "Enabled" : "Disabled"],
    ["Log rotation", `${logs.max_bytes} bytes per file · ${logs.backup_count} rotated files`],
  ];
  const preferences = element("dl", undefined, "card preferences");
  for (const [label, value] of rows) {
    const row = element("div");
    const description = element("dd");
    description.append(element("code", value));
    row.append(element("dt", label), description);
    preferences.append(row);
  }
  panel.append(preferences, element("p", "Edit config.ini and restart DotPort to apply changes. Use dotport --root PATH ui to manage a different directory."));
}

function helpPage() {
  heading("Help", "Using DotPort on this machine.");
  const topics = [
    ["Install and upgrade", "Use pipx install dotport to install, then pipx upgrade dotport to upgrade. For a pip installation, use python -m pip install --upgrade dotport in your environment."],
    ["Start the UI", "Run dotport ui and open the exact loopback URL printed in your terminal. Use dotport ui --open to launch the browser, or Ctrl+C to stop the server."],
    ["Find and edit configurations", "Search by category, tool, name or path. Expand a category and open an individual file. To create a missing file, expand Missing configurations and choose Create file or Create from template when offered. Saving a change backs up the previous contents. If the file changed on disk, copy your draft before refreshing, then reconcile the changes before saving."],
    ["Backups and restoration", "Use Back up on-disk file in an editor to create a manual backup. In Backups, select Restore to recover earlier contents or Undo creation to remove a file created by DotPort. Confirm the target before proceeding."],
    ["Export and import", "In Transfer → Export, select files, review their contents and download the ZIP. Exports are not encrypted. In Transfer → Import, open a DotPort ZIP or legacy JSON manifest, preview the plan, and apply selected changes. Replaced files are backed up."],
    ["Application configuration and themes", "Settings shows the path to config.ini. Set theme = light or theme = dark in [ui] for the application and in [editor] for the editor. Restart DotPort to apply changes. The editor defaults to dark with CodeMirror and syntax highlighting. In [editor], set engine = native for a plain textarea, or syntax_highlighting = false to keep CodeMirror without syntax colors."],
    ["Logging", "Settings shows the log path and preferences. The [logging] section controls level, file_logging, max_bytes and backup_count. If file logging is disabled or unavailable, use console diagnostics."],
    ["Troubleshooting", "If the page cannot connect, check that the server is still running and use its exact URL. Run dotport doctor to inspect supported paths. If a link is broken, fix it outside DotPort and refresh."],
  ];
  const topicsCard = element("div", undefined, "card help-topics");
  for (const [title, detail] of topics) {
    const topic = element("section");
    topic.append(element("h2", title), element("p", detail));
    topicsCard.append(topic);
  }
  panel.append(topicsCard);
}

function transferPage() {
  heading("Transfer", "Move selected configurations between machines.");
  const views = element("nav", undefined, "transfer-nav");
  views.setAttribute("aria-label", "Transfer views");
  for (const name of ["Export", "Import"]) {
    const view = button(name, async () => {
      if (transferView === name) return;
      transferView = name;
      await render();
      panel.querySelector('.transfer-nav [aria-current="page"]').focus();
    });
    if (transferView === name) view.setAttribute("aria-current", "page");
    views.append(view);
  }
  panel.append(views);
  if (transferView === "Export") exportPage();
  else importPage();
}

async function render() {
  const current = ++generation;
  for (const editor of activeEditors) editor.destroy();
  activeEditors.clear();
  drafts.clear();
  panel.replaceChildren();
  navigation.replaceChildren();
  for (const name of ["Configurations", "Backups", "Transfer", "Settings", "Help"]) {
    const tab = button(name, async () => {
      if (name === page || !confirmDiscard()) return;
      page = name;
      await render();
      if (page === name) panel.focus();
    });
    tab.prepend(icon(name));
    if (name === page) tab.setAttribute("aria-current", "page");
    navigation.append(tab);
  }
  if (page === "Configurations") configurationBrowser(current);
  else if (page === "Backups") await history(current);
  else if (page === "Transfer") transferPage();
  else if (page === "Settings") await settings(current);
  else helpPage();
}

function confirmDiscard() {
  return !drafts.size || confirm("Discard unsaved configuration edits?");
}

async function refresh({confirmDrafts = false} = {}) {
  const current = generation;
  const next = await api("/api/status");
  if (current !== generation || (confirmDrafts && !confirmDiscard())) return;
  status = next;
  await render();
}

window.addEventListener("beforeunload", event => {
  if (drafts.size) {
    event.preventDefault();
    event.returnValue = "";
  }
});
document.querySelector("#refresh").addEventListener("click", async () => {
  try { await refresh({confirmDrafts: true}); } catch (error) { notice(error.message, true); }
});
refresh().catch(error => notice(error.message, true));
