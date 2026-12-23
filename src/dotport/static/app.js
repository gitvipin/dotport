"use strict";

const panel = document.querySelector("#panel");
const navigation = document.querySelector("#navigation");
const message = document.querySelector("#message");
let status;
let page = "Overview";
let generation = 0;
const drafts = new Set();

function element(tag, content, className) {
  const node = document.createElement(tag);
  if (content !== undefined) node.textContent = content;
  if (className) node.className = className;
  return node;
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
  panel.append(element("h1", title), element("p", detail));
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
    const missing = element("p", "This file does not exist. Enter content or create an empty file.");
    missing.hidden = current.status !== "missing";
    node.append(missing);
    function request(route, extra) {
      return api(route, {id: item.id, revision: current.revision,
        approved_destination: approvedDestination, ...extra});
    }
    const editor = element("textarea");
    editor.value = current.content;
    let baseline = editor.value;
    function update(result) {
      current = result;
      syncListing();
      baseline = current.content.replace(/\r\n?/g, "\n");
      if (editor.value === baseline) drafts.delete(item.id);
      else drafts.add(item.id);
      saveButton.textContent = current.status === "missing" ? "Create file" : "Save";
      missing.hidden = current.status !== "missing";
      backupButton.hidden = !readable(current);
    }
    editor.spellcheck = false;
    editor.setAttribute("aria-label", item.label);
    editor.addEventListener("input", () => {
      if (editor.value === baseline) drafts.delete(item.id);
      else drafts.add(item.id);
    });
    node.append(editor);
    const actions = element("div", undefined, "bar");
    const saveButton = button(current.status === "missing" ? "Create file" : "Save", async () => {
      if (editor.value === baseline && current.revision !== null) {
        notice("No change.");
        return;
      }
      const crlf = current.content.includes("\r\n") && !current.content.replaceAll("\r\n", "").includes("\n");
      const submitted = crlf ? editor.value.replaceAll("\n", "\r\n") : editor.value;
      const result = await request("/api/save", {content: submitted});
      if (generation !== currentGeneration) return;
      update(result);
      saved(result, "Saved");
    }, true);
    const backupButton = button("Back up on-disk file", async () => {
      saved(await request("/api/backup"), "Backup created");
    });
    backupButton.hidden = !readable(current);
    actions.append(saveButton, backupButton);
    if (item.template) actions.append(button("Load template", async () => {
      if (!confirm("Replace this configuration with the example? Existing contents will be backed up.")) return;
      if (editor.value !== baseline && !confirm("Discard the unsaved edit?")) return;
      const result = await request("/api/template");
      if (generation !== currentGeneration) return;
      editor.value = result.content;
      update(result);
      saved(result, "Template loaded");
    }));
    node.append(actions);
  } catch (error) {
    if (generation === currentGeneration) node.append(element("p", error.message));
  }
}

function configurationBrowser(currentGeneration) {
  heading("Developer environment", "View, edit and back up your local tool preferences.");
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
    summary.append(element("h2", category), count);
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
      const rows = [];
      for (const item of [...files].sort((a, b) => Number(found(b)) - Number(found(a)))) {
        const file = element("details", undefined, "catalog-file");
        const title = element("summary");
        const badge = element("span");
        const updateListing = (fileStatus = item.status) => {
          badge.textContent = fileStatus;
          badge.className = `badge ${fileStatus}`;
          updateCount();
        };
        updateListing();
        title.append(element("strong", item.label), badge, element("code", item.path));
        file.append(title);
        node.append(file);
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
      toolRows.push({node, rows});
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
      for (const {node, rows} of toolRows) {
        for (const {file, fields} of rows) {
          file.hidden = Boolean(query) && !fields.some(value => value.includes(query));
        }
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
        const result = await api("/api/restore", {id: item.id, backup: record.id,
          approved_destination: record.destination || undefined});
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

async function render() {
  const current = ++generation;
  panel.replaceChildren();
  document.querySelector("#breadcrumb").textContent = `Workspace / ${page}`;
  navigation.replaceChildren();
  for (const name of ["Overview", "Export", "Import", "Backups", "Utilities", "Settings"]) {
    const tab = button(name, async () => {
      if (name === page || !discard()) return;
      page = name;
      await render();
    });
    if (name === page) tab.setAttribute("aria-current", "page");
    navigation.append(tab);
  }
  if (page === "Overview") {
    configurationBrowser(current);
  } else if (page === "Backups") {
    await history(current);
  } else if (page === "Export") {
    exportPage();
  } else if (page === "Import") {
    importPage();
  } else if (page === "Utilities") {
    heading("Utilities", "Use the CLI for environment diagnostics.");
    panel.append(element("code", "dotport doctor"));
  } else if (page === "Settings") {
    heading("Workspace settings", `DotPort ${status.version} · Loopback only`);
    panel.append(element("p", "Configuration root"), element("code", status.root));
    panel.append(element("p", "To manage a different directory, restart DotPort with --root before ui."));
  }
}

function discard() {
  if (drafts.size && !confirm("Discard unsaved edits?")) return false;
  drafts.clear();
  return true;
}

async function refresh() {
  status = await api("/api/status");
  await render();
}

window.addEventListener("beforeunload", event => {
  if (drafts.size) {
    event.preventDefault();
    event.returnValue = "";
  }
});
document.querySelector("#refresh").addEventListener("click", async () => {
  if (!discard()) return;
  try { await refresh(); } catch (error) { notice(error.message, true); }
});
refresh().catch(error => notice(error.message, true));
