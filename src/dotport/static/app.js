"use strict";

const panel = document.querySelector("#panel");
const navigation = document.querySelector("#navigation");
const message = document.querySelector("#message");
let status;
let page = "Configurations";
let transferView = "Export";
let generation = 0;
let settingsDirty = false;
let settingsSaving = false;
const drafts = new Set();
const activeEditors = new Set();

function element(tag, content, className) {
  const node = document.createElement(tag);
  if (content !== undefined) node.textContent = content;
  if (className) node.className = className;
  return node;
}

const iconPaths = {
  Configurations: "M7 3h8l5 5v13H7zM15 3v5h5M4 18V6m6 7h7m-7 4h7",
  Backups: "M3 4h18v5H3zM5 9v11h14V9m-9 4h4",
  Transfer: "M3 7h17m-4-4 4 4-4 4M21 17H4m4-4-4 4 4 4",
  Settings: "M10 3h4l.5 3 1.5.9 2.9-1 2 3.4-2.4 2v1.7l2.4 2-2 3.4-2.9-1-1.5.9-.5 3h-4l-.5-3-1.5-.9-2.9 1-2-3.4 2.4-2v-1.7l-2.4-2 2-3.4 2.9 1 1.5-.9zM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0z",
  Help: "M12 6C9 3 5 3 3 4v14c3-1 6 0 9 2 3-2 6-3 9-2V4c-2-1-6-1-9 2zm0 0v14",
  Catalog: "M4 7h16M4 12h16M4 17h16M8 5v4m8 1v4m-6 1v4",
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

function button(label, action, primary = false, isDisabled = () => false) {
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
      item.disabled = isDisabled();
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
      if (catalogTab !== "Missing") {
        node.append(element("p", "This file is now missing. Refresh to find it under Missing."));
        return;
      }
      const actions = element("div", undefined, "bar");
      async function create(route, extra) {
        const result = await request(route, extra);
        if (generation !== currentGeneration) return;
        await refresh({nextTab: "Managed", openId: item.id});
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

const catalogTabs = ["Managed", "Discovered", "Missing"];
const standardCategories = ["Shell", "Development tools", "Editors", "AI tools", "Remote access", "Custom"];
const syntaxTypes = {"text": "Plain text", "shell": "Shell", "ini": "INI", "json": "JSON",
  "jsonc": "JSON with comments", "toml": "TOML"};
const statusLabels = {"approval-required": "Approval required", broken: "Broken link",
  circular: "Circular link", unsupported: "Unsupported path", unreadable: "Inaccessible"};
let catalogTab = "Managed";
let catalogQuery = "";

function categoryChoices() {
  return [...new Set([...standardCategories, ...status.registrations.map(item => item.browser_category)])];
}

function option(value, label = value) {
  const node = element("option", label);
  node.value = value;
  return node;
}

function field(label, input) {
  const node = element("label", label, "registration-field");
  node.append(input);
  return node;
}

let registryBusy = false;

async function changeRegistration(action, data, destination, feedback) {
  if (registryBusy || !confirmDiscard()) return;
  registryBusy = true;
  const current = generation;
  panel.inert = true;
  try {
    const result = await api(`/api/registry/${action}`, data);
    const next = await api("/api/status");
    if (generation !== current) return;
    status = next;
    catalogTab = destination(result, next);
    if (action !== "enabled" || data.enabled) catalogQuery = "";
    await render();
    panel.inert = false;
    document.querySelector("#config-tab-" + catalogTab)?.focus();
    notice(feedback);
  } finally {
    panel.inert = false;
    registryBusy = false;
  }
}

function registrationForm(item, {proposal, register} = {}) {
  const title = proposal ? "Register File" : item ? "Edit registration" : "Add File";
  const dialog = element("dialog", undefined, "registration-dialog card");
  const heading = element("h2", title);
  heading.id = "registration-title";
  dialog.setAttribute("aria-labelledby", heading.id);
  const form = element("form");
  const path = element("input");
  path.required = true;
  path.placeholder = "~/.config/tool/settings.toml";
  path.value = proposal?.path ?? item?.relative_path ?? "";
  path.readOnly = Boolean(item);
  const name = element("input");
  name.maxLength = 120;
  name.value = proposal?.name ?? item?.label ?? "";
  name.required = Boolean(proposal);
  const category = element("input");
  category.maxLength = 120;
  category.required = true;
  category.value = proposal?.category ?? item?.browser_category ?? "Custom";
  const choices = element("datalist");
  choices.id = "registration-categories";
  choices.append(...categoryChoices().map(value => option(value)));
  category.setAttribute("list", choices.id);
  const syntax = element("select");
  syntax.append(...Object.entries(syntaxTypes).map(([value, label]) => option(value, label)));
  const initialSyntax = proposal?.syntax ?? item?.syntax ?? "text";
  if (!Object.hasOwn(syntaxTypes, initialSyntax)) syntax.append(option(initialSyntax));
  syntax.value = initialSyntax;
  if (!item && !proposal) path.addEventListener("input", () => {
    const portable = path.value.trim().replace(/^~\//, "").replace(/\/$/, "");
    const known = [...status.registrations, ...status.candidates].find(entry => entry.relative_path === portable);
    const basename = portable.split("/").at(-1);
    name.placeholder = known?.label || basename || "Suggested from path";
    if (!syntax.dataset.changed) {
      const extension = basename.split(".").at(-1).toLowerCase();
      const inferred = extension === "sh" || /(?:bash|zsh)(?:rc|_profile|env)$/.test(basename) ? "shell" :
        Object.hasOwn(syntaxTypes, extension) ? extension : "text";
      syntax.value = Array.from(syntax.options).some(entry => entry.value === known?.syntax)
        ? known.syntax : inferred;
    }
  });
  syntax.addEventListener("change", () => { syntax.dataset.changed = "true"; });
  const actions = element("div", undefined, "bar");
  const submit = element("button", proposal ? "Register File" : item ? "Save registration" : "Register file", "primary");
  submit.type = "submit";
  const cancel = button("Cancel", () => dialog.close());
  actions.append(submit, cancel);
  const error = element("p", undefined, "registration-error");
  error.setAttribute("role", "alert");
  error.hidden = true;
  form.append(field("File path", path), field("Display name", name), field("Category", category),
    choices, field("Syntax highlighting", syntax), error, actions);
  dialog.append(heading);
  if (proposal) dialog.append(element("p", "Use a path relative to the selected root. Registration creates or changes no configuration file and persists even if you cancel the import."));
  else if (!item) dialog.append(element("p", "Use a path relative to the selected root. Registration does not create or change the file. If it doesn’t exist, look in Missing."));
  else dialog.append(element("p", "Changes apply to the registration, not the file contents."));
  dialog.append(form);
  dialog.addEventListener("close", () => dialog.remove());
  form.addEventListener("submit", async event => {
    event.preventDefault();
    error.hidden = true;
    const data = item ? {id: item.id} : {path: path.value.trim()};
    if (name.value !== (item?.label ?? "")) data.name = name.value;
    if (!item || category.value !== item.browser_category) data.category = category.value;
    if (!item || syntax.value !== item.syntax) data.syntax = syntax.value;
    submit.disabled = cancel.disabled = true;
    try {
      if (proposal) {
        await register({...data, name: name.value});
        dialog.close();
      } else {
        await changeRegistration(item ? "update" : "add", data, (result, next) =>
          next.targets.find(entry => entry.id === result.id)?.status === "missing" ? "Missing" : "Managed",
        item ? "Registration updated." : "File registered. Its contents were not changed.");
      }
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    } finally {
      submit.disabled = cancel.disabled = false;
    }
  });
  panel.append(dialog);
  dialog.showModal();
}

function manageCandidate(item, category) {
  return changeRegistration("manage", {id: item.id, path: item.relative_path, category},
    () => "Managed", "File is now managed.");
}

function configurationRow(item, currentGeneration, openId) {
  const file = element("details", undefined, "catalog-file");
  const title = element("summary");
  title.append(element("strong", item.label));
  const badge = element("span", undefined, "badge");
  const updateListing = (fileStatus = item.status) => {
    const label = statusLabels[fileStatus] || {symlink: "Linked", missing: "Managed · missing"}[fileStatus] || "";
    badge.textContent = label;
    badge.hidden = !label;
    badge.className = `badge ${fileStatus}`;
  };
  updateListing();
  title.append(badge, element("code", item.path));
  const body = element("div", undefined, "catalog-editor");
  const actions = element("div", undefined, "bar");
  actions.append(button("Edit registration", () => registrationForm(item)),
    button("Unmanage", async () => {
      if (!confirm("Stop managing this configuration? The file will not be deleted, backups will be retained, and you can enable management again.")) return;
      await changeRegistration("enabled", {id: item.id, enabled: false},
        () => catalogTab, "File unmanaged. Its contents and backups were retained.");
    }));
  file.append(title, body, actions);
  function openEditor() {
    if (!file.open) return;
    file.removeEventListener("toggle", openEditor);
    if (readable(item) || ["approval-required", "missing"].includes(item.status)) {
      configuration(item, body, currentGeneration, updateListing).then(editor => {
        if (item.id === openId) editor?.focus();
      });
    } else {
      body.append(element("p", "DotPort cannot open this path. Check that it is a readable, supported file, then refresh."));
    }
  }
  file.addEventListener("toggle", openEditor);
  file.open = item.id === openId;
  return file;
}

function candidateRow(item) {
  const row = element("article", undefined, "catalog-file candidate-row");
  const details = element("div");
  details.append(element("strong", item.label), element("code", "~/" + item.relative_path));
  const actions = element("div", undefined, "bar");
  if (catalogTab === "Discovered") {
    if (item.enabled === false) {
      details.append(element("small", "Management disabled"));
      actions.append(button("Re-enable", () => manageCandidate(item), true));
    } else {
      const category = element("select");
      category.append(...categoryChoices().map(value => option(value)));
      category.value = item.browser_category;
      actions.append(field("Category", category),
        button("Manage", () => manageCandidate(item,
          category.value === item.browser_category ? undefined : category.value), true));
    }
  } else {
    details.append(element("small", item.enabled === false ? "Management disabled" : "Not registered"));
    if (item.enabled === false) actions.append(button("Re-enable", () =>
      changeRegistration("enabled", {id: item.id, enabled: true}, () => "Missing", "File is now managed. It does not exist yet.")));
  }
  row.append(details);
  if (actions.children.length) row.append(actions);
  return row;
}

function configurationBrowser(currentGeneration, openId) {
  heading("Config Files", "Find and manage your local tool settings.");
  const tabItems = {
    Managed: status.targets.filter(item => item.status !== "missing"),
    Discovered: [...status.candidates, ...status.registrations.filter(item => !item.enabled)].filter(readable),
    Missing: [...status.registrations, ...status.candidates].filter(item => item.status === "missing"),
  };
  const tabList = element("div", undefined, "bar config-tabs");
  tabList.setAttribute("role", "tablist");
  tabList.setAttribute("aria-label", "Configuration lists");
  const results = element("div");
  results.id = "config-results";
  results.setAttribute("role", "tabpanel");
  results.setAttribute("aria-labelledby", "config-tab-" + catalogTab);
  const tabs = new Map();
  for (const name of catalogTabs) {
    const tab = button(name, async () => {
      if (name === catalogTab || registryBusy || !confirmDiscard()) return;
      catalogTab = name;
      await render();
      document.querySelector("#config-tab-" + name)?.focus();
    });
    tab.id = "config-tab-" + name;
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-controls", results.id);
    tab.setAttribute("aria-selected", name === catalogTab);
    tab.tabIndex = name === catalogTab ? 0 : -1;
    tabs.set(name, tab);
    tabList.append(tab);
  }
  tabList.addEventListener("keydown", event => {
    const index = catalogTabs.indexOf(catalogTab);
    const names = {ArrowLeft: catalogTabs.at(index - 1), ArrowRight: catalogTabs[(index + 1) % catalogTabs.length],
      Home: catalogTabs[0], End: catalogTabs.at(-1)};
    if (!Object.hasOwn(names, event.key)) return;
    event.preventDefault();
    tabs.get(names[event.key]).click();
  });
  const toolbar = element("div", undefined, "bar config-toolbar");
  toolbar.append(tabList, button("Add File", () => registrationForm(), true));

  const searchLabel = element("label", "Search configurations");
  const search = element("input", undefined, "catalog-search");
  search.type = "search";
  search.placeholder = "Category, tool, file name or path";
  searchLabel.htmlFor = search.id = "catalog-search";
  search.value = catalogQuery;
  const empty = element("p");
  empty.setAttribute("role", "status");
  panel.append(toolbar, searchLabel, search, results);
  const groups = [];

  for (const category of categoryChoices()) {
    const items = tabItems[catalogTab].filter(item => item.browser_category === category);
    if (!items.length) continue;
    const section = element("details", undefined, "card catalog-category");
    const summary = element("summary");
    const count = element("span", undefined, "catalog-count");
    const description = element("div");
    const tools = [...new Set(items.map(item => item.tool))];
    description.append(element("h2", category));
    if (catalogTab === "Managed" && tools.some(tool => tool !== "Custom")) {
      description.append(element("span", tools.join(" · "), "category-tools"));
    }
    summary.append(Object.hasOwn(iconPaths, category) ? icon(category) : icon("Catalog"),
      description, count);
    section.append(summary);
    section.open = catalogTab === "Discovered" || items.some(item => item.id === openId);
    const toolGroups = [];
    for (const tool of catalogTab === "Managed" ? tools : [null]) {
      const node = element("div", undefined, tool ? "catalog-tool" : "");
      if (tool && tool !== "Custom") node.append(element("h3", tool));
      const rows = [];
      for (const item of items.filter(item => !tool || item.tool === tool)) {
        const row = item.enabled ? configurationRow(item, currentGeneration, openId) : candidateRow(item);
        rows.push({item, row});
        node.append(row);
      }
      section.append(node);
      toolGroups.push({node, rows});
    }
    results.append(section);
    groups.push({section, count, toolGroups, wasOpen: section.open});
  }
  results.append(empty);

  let searching = false;
  function filter() {
    catalogQuery = search.value;
    const query = catalogQuery.trim().toLowerCase();
    const matches = item => [item.browser_category, item.category, item.tool, item.label,
      item.path ?? "~/" + item.relative_path, item.relative_path, item.id]
      .some(value => value.toLowerCase().includes(query));
    for (const [name, tab] of tabs) tab.textContent = `${name} (${tabItems[name].filter(matches).length})`;
    for (const group of groups) {
      const {section, count, toolGroups} = group;
      if (query && !searching) group.wasOpen = section.open;
      let shown = 0;
      for (const {node, rows} of toolGroups) {
        for (const {item, row} of rows) row.hidden = !matches(item);
        const visible = rows.filter(({row}) => !row.hidden).length;
        shown += visible;
        node.hidden = !visible;
      }
      section.hidden = !shown;
      count.textContent = `${shown} ${shown === 1 ? "file" : "files"}`;
      if (query) section.open = Boolean(shown);
      else if (searching) section.open = group.wasOpen;
    }
    empty.hidden = tabItems[catalogTab].some(matches);
    empty.textContent = query ? "No matching configurations in this tab." : {
      Managed: "No existing managed configurations. Check Discovered or add a file.",
      Discovered: "No additional eligible configurations found. Add a file to manage a known path.",
      Missing: "No known or registered configurations are missing.",
    }[catalogTab];
    searching = Boolean(query);
  }
  search.addEventListener("input", filter);
  filter();
}
const backupReasons = {
  manual: "Manual backup", edit: "Before save", import: "Before import",
  template: "Before template load", restore: "Before restore",
};

function backupTime(record) {
  const date = new Date(record.time * 1000);
  const time = element("time", date.toLocaleString());
  time.dateTime = date.toISOString();
  return time;
}

async function reviewBackup(record, currentGeneration) {
  const undo = record.kind === "created";
  const request = {id: record.registration, backup: record.id, expected_path: record.path};
  let review = await api("/api/restore/preview", request);
  if (generation !== currentGeneration || panel.querySelector(".backup-dialog")) return;
  const dialog = element("dialog", undefined, "registration-dialog backup-dialog card");
  const title = element("h2", undo ? "Review undo creation" : "Review backup");
  title.id = "backup-review-title";
  dialog.setAttribute("aria-labelledby", title.id);
  const version = element("p");
  version.append(backupTime(record), " · ", element("code", record.id));
  const destination = element("p", "Destination: ");
  destination.append(element("code", review.destination));
  const preview = review.content === null
    ? element("p", "This record has no saved file. Undoing creation removes the file only if it is unchanged.")
    : element("pre", review.content || "(Empty file)", "file-preview");
  if (review.content !== null) {
    preview.setAttribute("aria-label", "Backup contents");
    preview.tabIndex = 0;
  }
  const error = element("p", undefined, "registration-error");
  error.setAttribute("role", "alert");
  const impact = element("p");
  const actions = element("div", undefined, "bar");
  const cancel = button("Cancel", () => dialog.close());
  let busy = false;
  const restore = button(undo ? "Confirm undo creation" : "Confirm restore", async () => {
    busy = true;
    cancel.disabled = true;
    try {
      const result = await api("/api/restore", {...request, revision: review.revision});
      dialog.close();
      if (generation !== currentGeneration) return;
      await refresh();
      saved(result, undo ? "Creation undone" : "Restored");
    } catch (failure) {
      error.textContent = failure.message;
    } finally {
      busy = false;
      cancel.disabled = false;
    }
  }, true, () => !review.revision);
  const approve = button("Approve linked destination", async () => {
    if (!confirmDestination(record.label, review.destination, "review and restore")) return;
    request.approved_destination = review.destination;
    try {
      const approved = await api("/api/restore/preview", request);
      if (approved.backup_revision !== review.backup_revision) {
        throw new Error("Backup changed; close the preview and review again.");
      }
      review = approved;
      update();
    } catch (failure) {
      error.textContent = failure.message;
    }
  });
  function update() {
    error.textContent = review.error || "";
    restore.hidden = !review.revision;
    restore.disabled = !review.revision;
    approve.hidden = !review.approval_required;
    impact.textContent = !review.revision ? "" : review.exists
      ? "DotPort will back up the current file before changing it."
      : undo ? "The destination is already missing." : "The destination file will be recreated.";
  }
  update();
  actions.append(approve, restore, cancel);
  dialog.append(title, element("p", record.label), version, destination);
  if (review.truncated || review.encoding === "hex") {
    dialog.append(element("p", (review.truncated ? "Preview truncated. " : "")
      + (review.encoding === "hex" ? "Contents shown as hexadecimal bytes. " : "")
      + "Restoration uses the complete backup."));
  }
  dialog.append(preview, impact, error, actions);
  dialog.addEventListener("cancel", event => { if (busy) event.preventDefault(); });
  dialog.addEventListener("close", () => dialog.remove());
  panel.append(dialog);
  dialog.showModal();
  cancel.focus();
}

async function history(currentGeneration) {
  heading("Backups", "Review an earlier version before restoring it.");
  const {backups} = await api("/api/backups");
  if (generation !== currentGeneration) return;
  if (!backups.length) {
    panel.append(element("p", "No backups yet. DotPort creates backups before replacing configuration files."));
    return;
  }

  const search = element("input");
  search.type = "search";
  search.placeholder = "Name or path";
  panel.append(field("Search backups", search));
  const results = element("div", undefined, "backup-groups");
  const empty = element("p", "No backups match your search.");
  empty.setAttribute("role", "status");

  const groups = new Map();
  for (const record of backups) {
    if (!groups.has(record.target)) {
      const group = card(record.label);
      const metadata = element("div", undefined, "backup-metadata");
      if (record.target) metadata.append(element("code", record.target));
      if (record.category) metadata.append(element("span", record.category));
      if (record.registration_status === "disabled") metadata.append(element("span", "Management disabled"));
      if (!record.registration && record.target) metadata.append(element("span", "Not registered"));
      const versions = element("ul", undefined, "backup-versions");
      group.append(metadata, versions);
      results.append(group);
      groups.set(record.target, {group, versions, query: [record.label, record.target, record.path].join(" ").toLowerCase()});
    }
    const version = element("li", undefined, "backup-version");
    const details = element("div", undefined, "backup-metadata");
    details.append(backupTime(record), element("code", record.id));
    const reason = backupReasons[record.reason];
    if (reason) details.append(element("span", reason));
    if (record.kind === "created") details.append(element("span", "Undo record"));
    if (record.kind === "invalid") details.append(element("span", "Invalid or damaged backup"));
    if (record.destination) details.append(element("code", record.destination));
    version.append(details);
    if (record.registration) {
      const label = record.registration_status === "disabled" ? "Preview"
        : record.kind === "created" ? "Undo creation" : "Restore";
      version.append(button(label, () => reviewBackup(record, currentGeneration)));
    }
    groups.get(record.target).versions.append(version);
  }

  search.addEventListener("input", () => {
    const query = search.value.trim().toLowerCase();
    let found = false;
    for (const item of groups.values()) {
      item.group.hidden = !item.query.includes(query);
      found ||= !item.group.hidden;
    }
    empty.hidden = found;
  });
  empty.hidden = true;
  panel.append(results, empty);
}

function confirmDestination(label, path, verb) {
  return confirm(`Allow DotPort to ${verb} through the ${label} link?\n\nResolved destination:\n${path}`);
}

function transferSelection(items, {actionLabel, run, changed = () => {}, initial = []}) {
  const view = element("div");
  const toolbar = element("div", undefined, "bar transfer-selection-bar");
  const count = element("span", undefined, "transfer-count");
  count.setAttribute("role", "status");
  toolbar.append(button("Select All", () => setChecked(choices, true)),
    button("Clear All", () => setChecked(choices, false)), count);
  const choices = [];
  const groups = [];
  const byCategory = new Map();
  for (const item of items) {
    if (!byCategory.has(item.category)) byCategory.set(item.category, []);
    byCategory.get(item.category).push(item);
  }

  for (const category of new Set([...categoryChoices(), ...byCategory.keys()])) {
    const entries = byCategory.get(category);
    if (!entries) continue;
    const section = element("section", undefined, "transfer-category");
    const title = element("h3");
    const categoryLabel = element("label", category);
    const titleControls = element("div", undefined, "transfer-category-label");
    const toggle = element("input");
    toggle.id = `transfer-group-${groups.length}`;
    toggle.type = "checkbox";
    const single = entries.length === 1;
    toggle.setAttribute("aria-label", single ? entries[0].label : category);
    title.append(categoryLabel);
    titleControls.append(toggle, title);
    const tally = element("span", undefined, "transfer-count");
    const header = element("div", undefined, "transfer-category-header");
    header.append(titleControls, tally);
    section.append(header);

    const group = [];
    for (const item of entries) {
      const row = element("div", undefined, "transfer-file");
      const control = single ? toggle : element("input");
      control.type = "checkbox";
      control.id = `transfer-file-${choices.length}`;
      control.disabled = !item.eligible;
      control.checked = item.eligible && initial.includes(item.id);
      const label = element("label", item.label, "transfer-file-label");
      label.htmlFor = control.id;
      const info = element("div", undefined, "transfer-file-info");
      info.append(label, element("code", item.path));
      if (item.destination) info.append(element("small", `→ ${item.destination}`));
      if (item.detail) {
        const explanation = element("small", item.detail, "transfer-file-detail");
        explanation.id = control.id + "-detail";
        control.setAttribute("aria-describedby", explanation.id);
        info.append(explanation);
      }
      if (!single) row.append(control);
      row.append(info);
      if (item.state) row.append(element("span", item.state, "transfer-file-state"));
      row.classList.toggle("ineligible", control.disabled);
      if (item.register) {
        const register = button(item.registrationAction, item.register);
        register.setAttribute("aria-label", `${item.registrationAction} for ${item.label}`);
        row.append(register);
      }
      if (item.approve) {
        const approve = button("Approve link", async () => {
          if (!await item.approve()) return;
          control.disabled = false;
          row.classList.remove("ineligible");
          info.querySelector(".transfer-file-detail")?.remove();
          control.removeAttribute("aria-describedby");
          approve.remove();
          update();
          control.focus();
        });
        approve.setAttribute("aria-label", `Approve link for ${item.label}`);
        row.append(approve);
      }
      const choice = {id: item.id, control};
      group.push(choice);
      choices.push(choice);
      control.addEventListener("change", update);
      section.append(row);
    }
    categoryLabel.htmlFor = toggle.id;
    if (!single) toggle.addEventListener("change", () => setChecked(group, toggle.checked));
    groups.push({toggle, tally, group});
    view.append(section);
  }

  function selected() {
    return choices.filter(({control}) => control.checked && !control.disabled).map(({id}) => id);
  }

  function setChecked(group, checked) {
    for (const {control} of group) {
      if (!control.disabled) control.checked = checked;
    }
    update();
  }

  let running = false;
  const action = button(actionLabel, async () => {
    running = true;
    try {
      await run(selected());
    } finally {
      running = false;
    }
  }, true, () => running || !selected().length);

  function update() {
    const size = selected().length;
    count.textContent = `${size} selected`;
    action.textContent = `${actionLabel} (${size})`;
    action.disabled = running || !size;
    for (const {toggle, tally, group} of groups) {
      const eligible = group.filter(({control}) => !control.disabled);
      const checked = eligible.filter(({control}) => control.checked).length;
      toggle.disabled = !eligible.length;
      toggle.checked = eligible.length > 0 && checked === eligible.length;
      toggle.indeterminate = checked > 0 && checked < eligible.length;
      tally.textContent = `${checked}/${eligible.length} selected`;
    }
    changed();
  }

  view.prepend(toolbar);
  const footer = element("div", undefined, "bar transfer-action");
  footer.append(action);
  view.append(footer);
  update();
  return {view, selected};
}

function exportPage() {
  heading("Export environment", "Choose the files to include in your ZIP.");
  panel.append(element("p", "ZIP archives are not encrypted and may contain sensitive settings. Review every file before sharing."));
  const current = generation;
  const details = element("section");
  const approvals = Object.create(null);
  const targets = status.targets.filter(item => item.status !== "missing");
  if (!targets.length) {
    panel.append(element("p", "No existing managed files to export. Add or manage a file in Config Files."));
  }
  let selectionRevision = 0;
  const items = targets.map(item => ({
    id: item.id,
    category: item.browser_category,
    label: item.label,
    path: "~/" + item.relative_path,
    destination: item.status === "approval-required" ? item.destination : null,
    eligible: readable(item),
    detail: statusLabels[item.status],
    approve: item.status === "approval-required" ? () => {
      if (!confirmDestination(item.label, item.destination, "read")) return false;
      approvals[item.id] = item.destination;
      return true;
    } : undefined,
  }));
  const picker = transferSelection(items, {
    actionLabel: "Review export",
    changed: () => {
      selectionRevision++;
      details.replaceChildren();
    },
    run: async ids => {
      const request = {ids, approvals: Object.fromEntries(ids.filter(id => approvals[id]).map(id => [id, approvals[id]]))};
      const version = selectionRevision;
      details.replaceChildren();
      const reviewed = await api("/api/export/review", request);
      if (current !== generation || version !== selectionRevision) return;
      for (const item of reviewed.items) {
        const file = element("details");
        const label = targets.find(target => target.id === item.id).label;
        file.append(element("summary", `${label} · ${item.destination || item.path}`));
        if (item.warning) file.append(element("p", item.warning));
        file.append(element("pre", item.content, "file-preview"));
        details.append(file);
      }
      details.append(button(`Download ZIP (${ids.length})`, async () => {
        const blob = await api("/api/export/zip", {...request, review: reviewed.review}, true);
        if (current !== generation || version !== selectionRevision) return;
        const url = URL.createObjectURL(blob);
        const link = element("a");
        link.href = url;
        link.download = "dotport-environment.zip";
        link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        notice("ZIP downloaded. Keep it private and review it before sharing.");
      }, true));
    },
  });
  panel.append(picker.view, details);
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
  const viewGeneration = generation;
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

  async function showPreview(initial = []) {
    const current = ++revision;
    preview.replaceChildren();
    const kind = file?.name.toLowerCase().split(".").pop();
    if (!["zip", "json"].includes(kind)) throw new Error("Select a .zip archive or .json manifest.");
    if (file.size > 8 * 1024 * 1024 + (kind === "zip" ? 65536 : 0)) {
      throw new Error("The selected file exceeds the import size limit.");
    }
    const encoded = upload ?? await encodeUpload(file);
    if (viewGeneration !== generation || current !== revision) return;
    upload = encoded;
    const request = {upload, kind, approvals: {...approvals}};
    const {plan} = await api("/api/import/preview", request);
    if (viewGeneration !== generation || current !== revision) return;
    const byId = new Map(status.targets.map(item => [item.id, item]));
    const states = {create: "New", replace: "Changed", unchanged: "Unchanged", blocked: "Blocked",
      "registration-required": "Registration required"};
    async function register(item, change) {
      if (viewGeneration !== generation || current !== revision) return;
      await api("/api/import/register", {...request, id: item.id, ...change});
      const updated = await api("/api/status");
      if (viewGeneration !== generation || current !== revision) return;
      status = updated;
      await showPreview(picker.selected());
      notice("Registration saved. No configuration file was written.");
    }
    const items = plan.map(item => {
      const registration = byId.get(item.id);
      const label = registration?.label ?? item.registration?.name ?? item.id;
      const needsApproval = item.status === "approval-required" && item.destination;
      const disabled = item.status === "disabled";
      return {
        id: item.id,
        label,
        category: registration?.browser_category ?? item.registration?.category ?? "Custom",
        path: registration && item.path === registration.path
          ? "~/" + registration.relative_path : item.path,
        destination: item.destination !== item.path ? item.destination : null,
        eligible: item.action === "create" || item.action === "replace",
        state: states[item.action],
        detail: needsApproval ? "Approve this link before selecting." :
          item.action === "unchanged" ? "Already matches the archive." : item.reason,
        registrationAction: disabled ? "Re-enable File" : "Register File",
        register: item.registration ? async () => {
          if (disabled) {
            if (!confirm(`Re-enable ${label} at ${item.path}? This registration stays enabled even if you cancel the import.`)) return;
            await register(item, {enable_path: item.path});
          } else {
            registrationForm(null, {proposal: item.registration,
              register: proposal => register(item, {proposal})});
          }
        } : undefined,
        approve: needsApproval ? async () => {
          if (!confirmDestination(label, item.destination, "read and write")) return;
          approvals[item.id] = item.destination;
          await showPreview(picker.selected());
        } : undefined,
      };
    });
    const picker = transferSelection(items, {
      actionLabel: "Apply selected files",
      initial,
      run: async selected => {
        if (!confirm(`Apply ${selected.length} selected file(s)? Replaced files will be backed up.`)) return;
        const applied = await api("/api/import/apply", {...request, plan, selected});
        if (viewGeneration !== generation || current !== revision) return;
        preview.replaceChildren();
        const results = card("Import results");
        for (const result of applied.results) {
          const backup = result.backup ? ` · Backup: ${result.backup}` : "";
          const error = result.error ? ` · ${result.error}` : "";
          results.append(element("p", `${byId.get(result.id)?.label ?? result.id}: ${result.action}${backup}${error}`));
        }
        preview.append(results);
        const failed = applied.results.some(result => result.action === "failed");
        notice(failed ? "Some items failed. Review the results and preview again before retrying." : "Selected configurations applied.", failed);
      },
    });
    preview.append(picker.view);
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
  let current = await api("/api/settings");
  if (generation !== currentGeneration) return;

  const form = element("form", undefined, "settings-form");
  const sections = element("div", undefined, "settings-sections");
  const appearance = card("Appearance");
  const editor = card("Editor");
  const logging = card("Logging");
  const general = card("General");
  const fields = new Map();
  const pageSettings = document.documentElement.dataset;

  function control(section, key, label, choices) {
    const input = element(choices ? "select" : "input");
    if (choices) input.append(...choices.map(([value, caption]) => option(value, caption)));
    fields.set(key, input);
    section.append(field(label, input));
    return input;
  }

  const themes = [["light", "Light"], ["dark", "Dark"]];
  control(appearance, "theme", "Application theme", themes);
  control(editor, "editor_theme", "Editor theme", themes);
  control(editor, "editor_engine", "Editor engine", [["codemirror", "CodeMirror"], ["native", "Native"]]);
  control(editor, "syntax_highlighting", "Syntax highlighting").type = "checkbox";
  const editorStatus = element("p", undefined, "settings-detail");
  const reload = button("Reload this tab", () => {
    if (confirmDiscard()) {
      settingsDirty = false;
      location.reload();
    }
  });
  editor.append(editorStatus, reload);

  control(logging, "log_level", "Log level", current.log_levels.map(level => [level, level]));
  control(logging, "file_logging", "Persistent file logging").type = "checkbox";
  const size = control(logging, "max_bytes", "Log rotation size (bytes)");
  size.inputMode = "numeric";
  size.pattern = "[0-9]+";
  size.required = true;
  const count = control(logging, "backup_count", "Retained log backups");
  count.type = "number";
  count.min = "1";
  count.max = String(current.max_backup_count);
  count.step = "1";
  count.required = true;
  const loggingStatus = element("p", undefined, "settings-detail");
  logging.append(loggingStatus);

  const info = element("dl", undefined, "preferences");
  for (const [label, value] of [
    ["Application version", `v${current.version}`],
    ["Configuration root", current.root],
    ["Application configuration", current.config_path],
    ["Log location", current.log_path],
  ]) {
    const row = element("div");
    const description = element("dd");
    description.append(element("code", value));
    row.append(element("dt", label), description);
    info.append(row);
  }
  general.append(info);

  const warning = element("p", undefined, "settings-detail settings-warning");
  const feedback = element("p", undefined, "settings-detail");
  feedback.setAttribute("role", "status");
  const error = element("p", undefined, "registration-error");
  error.setAttribute("role", "alert");
  error.hidden = true;
  const save = element("button", "Save Settings", "primary");
  save.type = "submit";
  const cancel = button("Cancel", () => {
    fill();
    error.hidden = true;
    update("Unsaved changes discarded.");
  }, false, () => !settingsDirty || settingsSaving);
  const actions = element("div", undefined, "bar settings-actions");
  actions.append(save, cancel, feedback);

  function fill() {
    for (const [key, input] of fields) {
      if (input.type === "checkbox") input.checked = current.preferences[key];
      else input.value = String(current.preferences[key]);
    }
  }

  function values() {
    return Object.fromEntries(Array.from(fields, ([key, input]) => [
      key, input.type === "checkbox" ? input.checked : input.type === "number" ? input.valueAsNumber : input.value,
    ]));
  }

  function applyAppearance() {
    const saved = current.preferences;
    pageSettings.theme = saved.theme;
    pageSettings.editorTheme = saved.editor_theme;
    pageSettings.syntaxHighlighting = String(saved.syntax_highlighting);
  }

  function update(message) {
    const draft = values();
    settingsDirty = Object.keys(draft).some(key => draft[key] !== current.preferences[key]);
    save.disabled = cancel.disabled = !settingsDirty || settingsSaving;
    feedback.textContent = message ?? (settingsDirty ? "Unsaved changes." : "No unsaved changes.");
    const engine = pageSettings.editorEngine === "native" ? "Native" : "CodeMirror";
    const enginePending = pageSettings.editorEngine !== current.preferences.editor_engine;
    editorStatus.textContent = `Editor engine in this tab: ${engine}. `
      + (enginePending ? "Reload this tab to apply the saved engine." : "Engine changes take effect after reloading this tab.")
      + (engine === "Native" ? " The native editor does not use syntax highlighting." : "");
    reload.hidden = !enginePending;
    reload.disabled = settingsSaving;
    const override = current.log_level_override ? " (command-line override)" : "";
    const destination = current.persistent_logging === null
      ? "Persistent file logging active."
      : `Persistent file logging not active: ${current.persistent_logging}.`;
    loggingStatus.textContent = `Running log level: ${current.log_level}${override}. ${destination} `
      + (current.logging_restart_required ? "Restart DotPort to apply saved logging changes."
        : "Logging changes take effect after restarting DotPort.");
    warning.textContent = current.warning || "";
    warning.hidden = !current.warning;
  }

  form.addEventListener("input", () => {
    error.hidden = true;
    update();
  });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (!settingsDirty || settingsSaving) return;
    if (!/^\d+$/.test(size.value) || /^0+$/.test(size.value)) {
      error.textContent = "Enter a positive whole number of bytes for log rotation.";
      error.hidden = false;
      size.focus();
      return;
    }
    const changed = Object.entries(values()).filter(([key, value]) => value !== current.preferences[key]);
    const changes = Object.fromEntries(changed);
    const expected = Object.fromEntries(changed.map(([key]) => [key, current.preferences[key]]));
    settingsSaving = true;
    error.hidden = true;
    for (const input of fields.values()) input.disabled = true;
    update("Saving settings…");
    let outcome;
    try {
      current = await api("/api/settings", {changes, expected});
      applyAppearance();
      fill();
      outcome = "Settings saved.";
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    } finally {
      settingsSaving = false;
      for (const input of fields.values()) input.disabled = false;
      update(outcome);
    }
  });
  sections.append(appearance, editor, logging, general);
  form.append(warning, sections, error, actions);
  panel.append(form);
  applyAppearance();
  fill();
  update();
}

function helpPage() {
  heading("Help", "Using DotPort on this machine.");
  const topics = [
    ["Install and upgrade", "Use pipx install dotport to install, then pipx upgrade dotport to upgrade. For a pip installation, use python -m pip install --upgrade dotport in your environment."],
    ["Start the UI", "Run dotport ui and open the exact loopback URL printed in your terminal. Use dotport ui --open to launch the browser, or Ctrl+C to stop the server."],
    ["Find and edit configurations", "Search across Managed, Discovered and Missing by category, tool, name or path. Open a file in Managed to edit it or change its registration. Manage a candidate in Discovered, or use Add File for a custom path. Registration never creates a file. To create a managed file, open its row in Missing and choose Create file or Create from template when offered. Saving a change backs up the previous contents. If the file changed on disk, copy your draft before refreshing, then reconcile the changes before saving."],
    ["Backups and restoration", "Use Back up on-disk file in an editor to create a manual backup. In Backups, select Restore to recover earlier contents or Undo creation to remove a file created by DotPort. Confirm the target before proceeding."],
    ["Export and import", "In Transfer → Export, select files, review their contents and download the ZIP. Exports are not encrypted. In Transfer → Import, open a DotPort ZIP or legacy JSON manifest, preview the plan, and apply selected changes. Replaced files are backed up."],
    ["Application configuration and themes", "Use Settings to save themes, editor engine and syntax highlighting in config.ini. Theme changes apply to this tab. Reload the tab to switch editor engines; the native editor does not use syntax highlighting."],
    ["Logging", "Use Settings to configure log level, persistent logging, rotation size and retained backups. Restart DotPort after saving logging changes. If file logging is disabled or unavailable, use console diagnostics."],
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

async function render(openId) {
  const current = ++generation;
  for (const editor of activeEditors) editor.destroy();
  activeEditors.clear();
  drafts.clear();
  settingsDirty = false;
  panel.replaceChildren();
  navigation.replaceChildren();
  for (const name of ["Configurations", "Backups", "Transfer", "Settings", "Help"]) {
    const tab = button(name === "Configurations" ? "Config Files" : name, async () => {
      if (name === page || registryBusy || !confirmDiscard()) return;
      page = name;
      await render();
      if (page === name) panel.focus();
    });
    tab.prepend(icon(name));
    if (name === page) tab.setAttribute("aria-current", "page");
    navigation.append(tab);
  }
  if (page === "Configurations") configurationBrowser(current, openId);
  else if (page === "Backups") await history(current);
  else if (page === "Transfer") transferPage();
  else if (page === "Settings") await settings(current);
  else helpPage();
}

function confirmDiscard() {
  if (settingsSaving) return false;
  if (settingsDirty) return confirm("Discard unsaved settings?");
  return !drafts.size || confirm("Discard unsaved configuration edits?");
}

async function refresh({confirmDrafts = false, nextTab, openId} = {}) {
  if (registryBusy) return;
  const current = generation;
  const next = await api("/api/status");
  if (current !== generation || registryBusy || (confirmDrafts && !confirmDiscard())) return;
  status = next;
  if (nextTab) catalogTab = nextTab;
  await render(openId);
}

window.addEventListener("beforeunload", event => {
  if (drafts.size || settingsDirty || settingsSaving) {
    event.preventDefault();
    event.returnValue = "";
  }
});
document.querySelector("#refresh").addEventListener("click", async () => {
  try { await refresh({confirmDrafts: true}); } catch (error) { notice(error.message, true); }
});
refresh().catch(error => notice(error.message, true));
