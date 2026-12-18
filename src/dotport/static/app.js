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

async function api(path, data) {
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
    function update(result) {
      current = result;
      const listed = status.targets.find(entry => entry.id === item.id);
      listed.status = approvedDestination && current.status === "symlink" ? "approval-required" : current.status;
      listed.destination = current.destination;
      baseline = current.content.replace(/\r\n?/g, "\n");
      if (editor.value === baseline) drafts.delete(item.id);
      else drafts.add(item.id);
      badge.textContent = current.status;
      badge.className = `badge ${current.status}`;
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

function transfer() {
  heading("Import / Export", "Move selected preferences between machines. Review settings before sharing.");
  const outbound = card("Export settings");
  const choices = [];
  for (const item of status.targets.filter(readable)) {
    const label = element("label", undefined, "option");
    const input = element("input");
    input.type = "checkbox";
    label.append(input, ` ${item.category} · ${item.label}`);
    outbound.append(label);
    choices.push([item.id, input]);
  }
  if (!choices.length) outbound.append(element("p", "No existing settings to export."));
  else outbound.append(button("Download dotport.json", async () => {
    const ids = choices.filter(([, input]) => input.checked).map(([id]) => id);
    const bundle = await api("/api/export", {ids});
    const url = URL.createObjectURL(new Blob([JSON.stringify(bundle, null, 2)], {type: "application/json"}));
    const link = element("a");
    link.href = url;
    link.download = "dotport.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    notice("Manifest prepared. Review it before sharing.");
  }, true));

  const inbound = card("Import settings");
  const input = element("input");
  input.type = "file";
  input.accept = ".json,application/json";
  input.setAttribute("aria-label", "DotPort JSON manifest");
  const preview = element("div");
  input.addEventListener("change", () => preview.replaceChildren());
  inbound.append(input, button("Preview import", async () => {
    preview.replaceChildren();
    const file = input.files[0];
    if (!file || file.size > 8 * 1024 * 1024) throw new Error("Select a DotPort manifest up to 8 MiB.");
    const bundle = JSON.parse(await file.text());
    const result = await api("/api/import/preview", {bundle});
    const rows = element("ul");
    for (const item of result.plan) rows.append(element("li", `${item.id}: ${item.action}`));
    preview.append(rows);
    const apply = button("Apply import", async () => {
      if (!confirm("Apply this plan? Replaced files will be backed up.")) return;
      const applied = await api("/api/import/apply", {bundle, plan: result.plan});
      await refresh();
      notice(`Import complete: ${applied.results.filter(item => item.action !== "unchanged").length} changed.`);
    }, true);
    apply.disabled = result.plan.some(item => item.action === "blocked");
    preview.append(apply);
  }), preview);
  panel.append(outbound, inbound);
}

async function render() {
  const current = ++generation;
  panel.replaceChildren();
  document.querySelector("#breadcrumb").textContent = `Workspace / ${page}`;
  const categories = [...new Set(status.targets.map(item => item.category))];
  navigation.replaceChildren();
  for (const name of ["Overview", ...categories, "Backups", "Import / Export", "Utilities", "Settings"]) {
    const tab = button(name, async () => {
      if (name === page || !discard()) return;
      page = name;
      await render();
    });
    if (name === page) tab.setAttribute("aria-current", "page");
    navigation.append(tab);
  }
  if (page === "Overview") {
    heading("Developer environment", "View, edit and back up your local tool preferences.");
    const grid = element("div", undefined, "grid");
    for (const category of categories) {
      const group = status.targets.filter(item => item.category === category);
      const node = card(category);
      node.append(element("p", `${group.filter(item => readable(item) || item.status === "approval-required").length} of ${group.length} files found`),
        button(`Open ${category}`, async () => { page = category; await render(); }));
      grid.append(node);
    }
    panel.append(grid);
  } else if (page === "Backups") {
    await history(current);
  } else if (page === "Import / Export") {
    transfer();
  } else if (page === "Utilities") {
    heading("Utilities", "Use the CLI for environment diagnostics.");
    panel.append(element("code", "dotport doctor"));
  } else if (page === "Settings") {
    heading("Workspace settings", `DotPort ${status.version} · Loopback only`);
    panel.append(element("p", "Configuration root"), element("code", status.root));
    panel.append(element("p", "To manage a different directory, restart DotPort with --root before ui."));
  } else {
    heading(page, "Only the files listed here are managed.");
    await Promise.all(status.targets.filter(item => item.category === page).map(item => {
      const node = card(item.label);
      panel.append(node);
      return configuration(item, node, current);
    }));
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
