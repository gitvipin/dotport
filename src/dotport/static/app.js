"use strict";

const panel = document.querySelector("#panel");
const navigation = document.querySelector("#navigation");
const message = document.querySelector("#message");
let status;
let page = "Configurations";
let transfer = "Export";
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

function button(label, action, primary = false, unavailable = () => false) {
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
      item.disabled = unavailable();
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

const syntax = {
  shell: /(?<comment>#.*$)|(?<string>"(?:\\.|[^"\\])*"|'[^']*')|(?<keyword>\b(?:alias|export|source|function|if|then|else|fi|for|do|done|case|esac)\b)|(?<variable>\$[\w]+|\$\{[^}]*\})/gm,
  json: /(?<comment>\/\/.*$|\/\*[\s\S]*?\*\/)|(?<string>"(?:\\.|[^"\\])*")|(?<keyword>\b(?:true|false|null)\b)|(?<number>-?\b\d+(?:\.\d+)?(?:e[+-]?\d+)?\b)/gim,
  ini: /(?<comment>[#;].*$)|(?<string>"(?:\\.|[^"\\])*"|'[^']*')|(?<section>^\s*\[[^\r\n\]]+\])|(?<keyword>[\w.-]+(?=\s*=))/gm,
  vim: /(?<comment>^\s*".*$)|(?<keyword>\b(?:set|let|syntax|filetype|map|noremap|nnoremap|autocmd|if|endif)\b)/gm,
};

const formats = {
  Aliases: "shell", Shell: "shell", "VS Code": "json", Claude: "json",
  Codex: "ini", Git: "ini", Vim: "vim", Screen: "shell",
};

function highlight(view, text, item) {
  const pattern = syntax[formats[item.category]];
  if (!pattern || text.length > 250000) {
    // Keep large files readable without building thousands of DOM nodes.
    view.textContent = text;
    return;
  }
  const content = document.createDocumentFragment();
  let offset = 0;
  for (const match of text.matchAll(pattern)) {
    content.append(text.slice(offset, match.index));
    const type = Object.keys(match.groups).find(name => match.groups[name] !== undefined);
    content.append(element("span", match[0], `syntax-${type}`));
    offset = match.index + match[0].length;
  }
  content.append(text.slice(offset));
  view.replaceChildren(content);
}

function preserveEndings(raw, before, after) {
  // The textarea normalizes CR and CRLF. Carry intact line breaks through edits.
  const endings = raw.match(/\r\n|\r|\n/g) || [];
  const preferred = endings[0] || "\n";
  let first = 0;
  while (first < Math.min(before.length, after.length) && before[first] === after[first]) first++;
  let tail = 0;
  while (tail < Math.min(before.length, after.length) - first &&
         before[before.length - tail - 1] === after[after.length - tail - 1]) tail++;
  const prefixCount = before.slice(0, first).split("\n").length - 1;
  const suffixCount = before.slice(before.length - tail).split("\n").length - 1;
  const count = after.split("\n").length - 1;
  let index = 0;
  return after.replace(/\n/g, () => {
    const position = index++;
    if (position < prefixCount) return endings[position];
    if (position >= count - suffixCount) return endings[endings.length - count + position];
    return endings[position] && count === endings.length ? endings[position] : preferred;
  });
}

async function configuration(item, node, currentGeneration, current, approvedDestination) {
  try {
    current ??= await api(`/api/config/${item.id}`);
    if (generation !== currentGeneration) return;
    const row = element("div", undefined, "bar");
    const badge = element("span", current.status, `badge ${current.status}`);
    row.append(element("code", current.path), badge);
    node.append(row);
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
        node.replaceChildren(element("h2", item.label));
        await configuration(item, node, currentGeneration, approved, current.destination);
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
    let previous = baseline;
    let raw = current.content;
    const view = element("pre", undefined, "file-preview configuration-preview");
    const viewing = current.status !== "missing";
    const toggle = button(viewing ? "Edit file" : "View highlighted", () => {
      editor.hidden = !editor.hidden;
      view.hidden = !editor.hidden;
      controls.hidden = editor.hidden;
      toggle.textContent = editor.hidden ? "Edit file" : "View highlighted";
      if (editor.hidden) highlight(view, raw, item);
      else editor.focus();
    });
    editor.hidden = viewing;
    view.hidden = !viewing;
    if (viewing) highlight(view, raw, item);
    function update(result) {
      current = result;
      const listed = status.targets.find(entry => entry.id === item.id);
      listed.status = approvedDestination && current.status === "symlink" ? "approval-required" : current.status;
      listed.destination = current.destination;
      node.dispatchEvent(new Event("configuration-change"));
      baseline = current.content.replace(/\r\n?/g, "\n");
      if (editor.value === baseline) {
        raw = current.content;
        previous = baseline;
        drafts.delete(item.id);
      } else drafts.add(item.id);
      badge.textContent = current.status;
      badge.className = `badge ${current.status}`;
      saveButton.textContent = current.status === "missing" ? "Create file" : "Save";
      missing.hidden = current.status !== "missing";
      backupButton.hidden = !readable(current);
    }
    editor.spellcheck = false;
    editor.setAttribute("aria-label", item.label);
    editor.addEventListener("input", () => {
      raw = editor.value === baseline ? current.content : preserveEndings(raw, previous, editor.value);
      previous = editor.value;
      if (editor.value === baseline) drafts.delete(item.id);
      else drafts.add(item.id);
    });
    node.append(toggle, view, editor);
    const controls = element("span");
    controls.hidden = viewing;
    const actions = element("div", undefined, "bar");
    const saveButton = button(current.status === "missing" ? "Create file" : "Save", async () => {
      if (editor.value === baseline && current.revision !== null) {
        notice("No change.");
        return;
      }
      const result = await request("/api/save", {content: raw});
      if (generation !== currentGeneration) return;
      update(result);
      saved(result, "Saved");
    }, true);
    const backupButton = button("Back up on-disk file", async () => {
      saved(await request("/api/backup"), "Backup created");
    });
    backupButton.hidden = !readable(current);
    controls.append(saveButton);
    actions.append(controls, backupButton);
    if (item.template) actions.append(button("Load template", async () => {
      if (!confirm("Replace this configuration with the example? Existing contents will be backed up.")) return;
      if (editor.value !== baseline && !confirm("Discard the unsaved edit?")) return;
      const result = await request("/api/template");
      if (generation !== currentGeneration) return;
      editor.value = result.content;
      update(result);
      if (editor.hidden) highlight(view, raw, item);
      saved(result, "Template loaded");
    }));
    node.append(actions);
  } catch (error) {
    if (generation === currentGeneration) node.append(element("p", error.message));
  }
}

async function history(currentGeneration) {
  heading("Backups", "Local recovery records, not portable ZIP exports.");
  panel.append(element("code", status.root));
  const {backups} = await api("/api/backups");
  if (generation !== currentGeneration) return;
  const filter = element("select");
  filter.setAttribute("aria-label", "Filter backups by configuration");
  filter.append(element("option", "All configurations"));
  for (const [key, label] of new Map(backups.filter(row => row.configuration)
    .map(row => [row.configuration, row.label]))) {
    const option = element("option", label);
    option.value = key;
    filter.append(option);
  }
  const listing = element("div");
  panel.append(filter, listing);
  function list() {
    listing.replaceChildren();
    const records = filter.selectedIndex ? backups.filter(row => row.configuration === filter.value) : backups;
    if (!records.length) listing.append(element("p", "No local backups for this selection."));
    for (const record of records) {
      const node = card(record.label || (record.target ? "Uncatalogued configuration" : "Unreadable backup"));
      const kind = {file: "File snapshot", linked: "Linked file snapshot", created: "Creation undo", invalid: "Invalid record"};
      if (record.target) node.append(element("p", record.target));
      node.append(element("p", `${new Date(record.time * 1000).toLocaleString()} · ${kind[record.kind]}`),
        element("code", record.id));
      if (record.destination) node.append(element("p", record.destination));
      const availability = !record.target ? "Unavailable: invalid or damaged record."
        : !record.configuration ? "Not in the browser catalog; no browser restore."
        : record.restorable ? "Available for recovery." : "Current target does not match restore requirements.";
      node.append(element("p", availability));
      if (record.restorable) {
        node.append(button(record.kind === "created" ? "Undo creation" : "Restore", async () => {
          const target = record.destination || record.target;
          if (!confirm(`Restore ${record.label} at ${target} using backup ${record.id}?`)) return;
          const result = await api("/api/restore", {id: record.configuration, backup: record.id,
            approved_destination: record.destination || undefined});
          await historyRefresh();
          saved(result, "Recovery completed");
        }));
      }
      listing.append(node);
    }
  }
  async function historyRefresh() {
    const response = await api("/api/backups");
    backups.splice(0, backups.length, ...response.backups);
    list();
  }
  filter.addEventListener("change", list);
  list();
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
      const actionable = ["create", "replace"].includes(item.action);
      row.classList.toggle("inactive", !actionable);
      const choice = checkbox(item.id, !actionable);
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
      if (item.action === "unchanged") action.append(element("div", "Already matches the imported file."));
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
    const eligible = choices.filter(choice => !choice.input.disabled);
    const selectedChoices = () => eligible.filter(choice => choice.input.checked);
    const all = checkbox("Select all actionable configurations", !eligible.length);
    const apply = button("Apply selected configurations", async () => {
      const selected = selectedChoices().map(choice => choice.id);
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
    }, true, () => !selectedChoices().length);
    function updateSelection() {
      const count = selectedChoices().length;
      all.input.checked = count > 0 && count === eligible.length;
      all.input.indeterminate = count > 0 && count < eligible.length;
      apply.disabled = count === 0;
    }
    all.input.addEventListener("change", () => {
      for (const {input} of eligible) input.checked = all.input.checked;
      updateSelection();
    });
    for (const {input} of eligible) input.addEventListener("change", updateSelection);
    preview.append(all.row, scroll, apply);
    if (plan.length && plan.every(item => item.action === "unchanged")) {
      preview.append(element("p", "All imported configurations are already up to date."));
    } else if (!eligible.length) {
      preview.append(element("p", "There are no changes available to apply."));
    }
    updateSelection();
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

function configurations(current) {
  heading("Configurations", "Find a file and open it to view, edit or back it up.");
  const search = element("input");
  search.type = "search";
  search.placeholder = "Search configurations";
  search.setAttribute("aria-label", "Search configurations");
  const state = element("select");
  state.setAttribute("aria-label", "Filter by status");
  for (const [value, label] of [["", "All statuses"], ["present", "Present"], ["symlink", "Linked"],
    ["missing", "Missing"], ["approval-required", "Needs approval"], ["problem", "Unavailable"]]) {
    const option = element("option", label);
    option.value = value;
    state.append(option);
  }
  const filters = element("div", undefined, "bar");
  filters.append(search, state);
  const empty = element("p", "No matching configurations.");
  empty.hidden = true;
  panel.append(filters, empty);
  const groups = {
    "Shell": ["Aliases", "Shell"],
    "Development tools": ["Git", "Vim", "Screen"],
    "Editors": ["VS Code"],
    "AI tools": ["Codex", "Claude"],
  };
  const listings = [];
  for (const [name, categories] of Object.entries(groups)) {
    const group = element("details", undefined, "card");
    group.open = true;
    group.append(element("summary", name));
    const rows = [];
    for (const item of status.targets.filter(item => categories.includes(item.category))) {
      const file = element("details", undefined, "configuration");
      const summary = element("summary", `${item.category} · ${item.label}`);
      const badge = element("span", item.status, `badge ${item.status}`);
      summary.append(badge);
      file.append(summary);
      const editor = element("div");
      file.append(editor);
      file.addEventListener("toggle", async () => {
        if (!file.open || editor.hasChildNodes()) return;
        const loading = element("p", "Loading configuration…");
        editor.append(loading);
        await configuration(item, editor, current);
        loading.remove();
        editor.addEventListener("configuration-change", () => {
          badge.textContent = item.status;
          badge.className = `badge ${item.status}`;
        });
      });
      rows.push({file, item});
      group.append(file);
    }
    listings.push({group, rows});
    panel.append(group);
  }
  function filter() {
    const query = search.value.trim().toLowerCase();
    for (const {group, rows} of listings) {
      for (const {file, item} of rows) {
        const matchesStatus = !state.value || state.value === item.status ||
          (state.value === "problem" && ["broken", "circular", "unsupported", "unreadable"].includes(item.status));
        file.hidden = !matchesStatus || ![item.label, item.category, item.path, item.id]
          .some(value => value.toLowerCase().includes(query));
      }
      group.hidden = rows.every(({file}) => file.hidden);
    }
    empty.hidden = listings.some(({group}) => !group.hidden);
  }
  search.addEventListener("input", filter);
  state.addEventListener("change", filter);
}

function settingsPage() {
  heading("Settings", `DotPort ${status.version} · Loopback only`);
  panel.append(element("p", "Configuration root"), element("code", status.root),
    element("p", "To change roots, restart with --root DIRECTORY before ui."));
  const choice = checkbox("Confirm before leaving a page with unsaved edits");
  choice.input.checked = status.settings.confirm_discard;
  panel.append(choice.row, button("Save preferences", async () => {
    const result = await api("/api/settings", {settings: {confirm_discard: choice.input.checked}});
    status.settings = result.settings;
    status.settings_warning = null;
    notice("Preferences saved.");
  }, true));
  if (status.settings_warning) notice(status.settings_warning, true);
}

async function render() {
  const current = ++generation;
  panel.replaceChildren();
  document.querySelector("#breadcrumb").textContent = page;
  navigation.replaceChildren();
  for (const name of ["Configurations", "Backups", "Transfer", "Settings", "Help"]) {
    const tab = button(name, async () => {
      if (name === page || !discard()) return;
      page = name;
      await render();
    });
    if (name === page) tab.setAttribute("aria-current", "page");
    navigation.append(tab);
  }
  if (page === "Configurations") {
    configurations(current);
  } else if (page === "Backups") {
    await history(current);
  } else if (page === "Transfer") {
    const controls = element("div", undefined, "bar");
    controls.setAttribute("aria-label", "Transfer mode");
    for (const mode of ["Export", "Import"]) {
      const tab = button(mode, async () => { transfer = mode; await render(); }, mode === transfer);
      tab.setAttribute("aria-pressed", String(mode === transfer));
      controls.append(tab);
    }
    panel.append(controls);
    if (transfer === "Export") exportPage();
    else importPage();
  } else if (page === "Settings") {
    settingsPage();
  } else if (page === "Help") {
    heading("Help", "Read DotPort’s documentation offline.");
    const guide = element("a", "Open the user guide and CLI reference");
    guide.href = "/help";
    panel.append(guide);
  }
}

function discard() {
  if (drafts.size && status.settings.confirm_discard && !confirm("Discard unsaved edits?")) return false;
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
