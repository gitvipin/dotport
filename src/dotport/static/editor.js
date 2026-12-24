"use strict";

function createNativeEditor(mount, {text, label, onChange}) {
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.spellcheck = false;
  textarea.setAttribute("aria-label", label);
  const changed = () => onChange(textarea.value);
  textarea.addEventListener("input", changed);
  mount.append(textarea);
  return {
    getText: () => textarea.value,
    setText: value => { textarea.value = value; },
    focus: () => textarea.focus(),
    setTheme: theme => { mount.dataset.editorTheme = theme; },
    setReadOnly: readOnly => { textarea.readOnly = readOnly; },
    destroy: () => {
      textarea.removeEventListener("input", changed);
      mount.remove();
    },
  };
}

async function createEditor(host, options) {
  const {editorEngine, editorTheme, syntaxHighlighting} = document.documentElement.dataset;
  const mount = document.createElement("div");
  mount.dataset.editorTheme = editorTheme;
  host.append(mount);
  if (editorEngine === "codemirror") {
    try {
      const {createCodeMirrorEditor} = await import("/codemirror.js");
      return createCodeMirrorEditor(mount, {
        ...options,
        theme: editorTheme,
        highlight: syntaxHighlighting === "true",
        styleNonce: document.querySelector('meta[name="editor-style-nonce"]').nonce,
      });
    } catch {
      mount.replaceChildren();
      const fallback = document.createElement("p");
      fallback.setAttribute("role", "status");
      fallback.textContent = "CodeMirror is unavailable. Using the native text editor.";
      host.prepend(fallback);
    }
  }
  return createNativeEditor(mount, options);
}
