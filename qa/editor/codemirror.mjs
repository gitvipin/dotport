import {history, historyKeymap} from "@codemirror/commands";
import {json} from "@codemirror/lang-json";
import {StreamLanguage, syntaxHighlighting} from "@codemirror/language";
import {properties} from "@codemirror/legacy-modes/mode/properties";
import {shell} from "@codemirror/legacy-modes/mode/shell";
import {toml} from "@codemirror/legacy-modes/mode/toml";
import {Compartment, EditorState} from "@codemirror/state";
import {EditorView, keymap, lineNumbers} from "@codemirror/view";
import {classHighlighter} from "@lezer/highlight";

const languages = {
  ini: () => StreamLanguage.define(properties),
  json,
  shell: () => StreamLanguage.define(shell),
  toml: () => StreamLanguage.define(toml),
};

export function createCodeMirrorEditor(mount, {text, label, language, onChange, theme, highlight, styleNonce}) {
  const editable = new Compartment();
  const skin = new Compartment();
  const extensions = [
    lineNumbers(),
    history(),
    keymap.of(historyKeymap),
    EditorView.lineWrapping,
    EditorView.cspNonce.of(styleNonce),
    EditorView.contentAttributes.of({"aria-label": label}),
    EditorView.updateListener.of(update => {
      if (update.docChanged) onChange(update.state.doc.toString());
    }),
    editable.of([]),
    skin.of(EditorView.darkTheme.of(theme === "dark")),
  ];
  if (highlight && languages[language]) {
    extensions.push(languages[language](), syntaxHighlighting(classHighlighter));
  }
  const view = new EditorView({parent: mount, doc: text, extensions});
  return {
    getText: () => view.state.doc.toString(),
    setText: value => view.dispatch({changes: {from: 0, to: view.state.doc.length, insert: value}}),
    focus: () => view.focus(),
    setTheme: theme => {
      mount.dataset.editorTheme = theme;
      view.dispatch({effects: skin.reconfigure(EditorView.darkTheme.of(theme === "dark"))});
    },
    setReadOnly: readOnly => view.dispatch({effects: editable.reconfigure([
      EditorState.readOnly.of(readOnly), EditorView.editable.of(!readOnly),
    ])}),
    destroy: () => {
      view.destroy();
      mount.remove();
    },
  };
}
