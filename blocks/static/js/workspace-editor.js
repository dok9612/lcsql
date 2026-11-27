// The code editor: CodeMirror 6 from the vendored bundle (blocks/static/vendor/codemirror.js, built once by
// scripts/build_editor.sh). If the bundle cannot be loaded, a <textarea> with tab / indent handling stands in.
//
// createEditor(parent, {lang: 'postgresql' | 'mysql' | 'python3', doc, label, onChange}) →
//   {kind: 'codemirror' | 'textarea', getValue(), setValue(text), setLang(lang, label), focus(), destroy()}
//
// setLang switches the highlighting (and the indent unit) in place, keeping the text, the cursor and the undo
// history: a SQL problem changes between its PostgreSQL and MySQL dialects. The PostgreSQL dialect comes from
// js/workspace-pgsql.js (the bundle exports only MySQL's).
//
// Colours are CSS custom properties (--ws-*) set in workspace.css from the app's shared variables, so the editor
// follows light and dark with the rest of the page and needs no theme switch.

import { postgresqlDialect } from './workspace-pgsql.js';

const BUNDLE = new URL('../vendor/codemirror.js', import.meta.url).href;
const SQL = new Set(['postgresql', 'mysql']);
let bundle = null;

function loadBundle() {
  bundle ??= import(BUNDLE);
  return bundle;
}

export async function createEditor(parent, options) {
  let cm;
  try {
    cm = await loadBundle();
  } catch (error) {
    bundle = null;
    console.warn('The editor bundle did not load; using a plain text area.', error);
    return textareaEditor(parent, options);
  }
  return codemirrorEditor(cm, parent, options);
}

function indentFor(lang) {
  return SQL.has(lang) ? '  ' : '    ';
}

function codemirrorEditor(cm, parent, { lang, doc, label, onChange }) {
  const { basicSetup, EditorState, EditorView, Compartment, keymap, indentWithTab, indentUnit,
    HighlightStyle, syntaxHighlighting, sql, MySQL, python, tags: t } = cm;

  const theme = EditorView.theme({
    '&': { height: '100%', color: 'var(--ws-text)', backgroundColor: 'var(--ws-code-bg)', fontSize: 'var(--ws-code-size)' },
    '&.cm-focused': { outline: 'none' },
    '.cm-scroller': { fontFamily: 'var(--ws-mono)', lineHeight: '1.5', overflow: 'auto' },
    '.cm-content': { caretColor: 'var(--ws-text)', padding: '8px 0' },
    '.cm-cursor, .cm-dropCursor': { borderLeftColor: 'var(--ws-text)' },
    '.cm-gutters': { backgroundColor: 'var(--ws-code-bg)', color: 'var(--ws-faint)', border: 'none' },
    '.cm-activeLine': { backgroundColor: 'var(--ws-line)' },
    '.cm-activeLineGutter': { backgroundColor: 'var(--ws-line)', color: 'var(--ws-muted)' },
    '&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection':
      { backgroundColor: 'var(--ws-selection)' },
    '.cm-selectionMatch': { backgroundColor: 'var(--ws-match)' },
    '&.cm-focused .cm-matchingBracket': { backgroundColor: 'var(--ws-match)', outline: '1px solid var(--ws-border-strong)' },
    '&.cm-focused .cm-nonmatchingBracket': { backgroundColor: 'transparent', outline: '1px solid var(--ws-bad)' },
    '.cm-foldPlaceholder': { backgroundColor: 'var(--ws-surface)', border: '1px solid var(--ws-border)', color: 'var(--ws-muted)' },
    '.cm-tooltip': { backgroundColor: 'var(--ws-surface)', color: 'var(--ws-text)', border: '1px solid var(--ws-border)', borderRadius: '6px' },
    '.cm-tooltip-autocomplete ul li[aria-selected]': { backgroundColor: 'var(--ws-accent)', color: 'var(--ws-on-accent)' },
    '.cm-panels': { backgroundColor: 'var(--ws-surface)', color: 'var(--ws-text)' },
    '.cm-panels.cm-panels-top': { borderBottom: '1px solid var(--ws-border)' },
    '.cm-panels.cm-panels-bottom': { borderTop: '1px solid var(--ws-border)' },
    '.cm-searchMatch': { backgroundColor: 'var(--ws-match)', outline: '1px solid var(--ws-border-strong)' },
    '.cm-searchMatch.cm-searchMatch-selected': { backgroundColor: 'var(--ws-selection)' },
    '.cm-textfield': { backgroundColor: 'var(--ws-bg)', color: 'var(--ws-text)', border: '1px solid var(--ws-border)' },
    '.cm-button': { backgroundImage: 'none', backgroundColor: 'var(--ws-surface)', color: 'var(--ws-text)', border: '1px solid var(--ws-border)' },
  });

  const highlight = HighlightStyle.define([
    { tag: [t.keyword, t.operatorKeyword, t.modifier, t.controlKeyword, t.definitionKeyword, t.moduleKeyword], color: 'var(--ws-syn-keyword)' },
    { tag: [t.string, t.special(t.string), t.character], color: 'var(--ws-syn-string)' },
    { tag: [t.number, t.bool, t.null, t.atom], color: 'var(--ws-syn-number)' },
    { tag: [t.comment, t.lineComment, t.blockComment, t.docComment], color: 'var(--ws-syn-comment)', fontStyle: 'italic' },
    { tag: [t.function(t.variableName), t.function(t.propertyName), t.standard(t.name)], color: 'var(--ws-syn-function)' },
    { tag: [t.typeName, t.className, t.namespace, t.self], color: 'var(--ws-syn-type)' },
    { tag: [t.definition(t.variableName), t.definition(t.propertyName)], color: 'var(--ws-syn-function)' },
    { tag: [t.operator, t.punctuation, t.bracket, t.separator], color: 'var(--ws-muted)' },
    { tag: t.invalid, color: 'var(--ws-bad)' },
  ]);

  const languageOf = (name) => (name === 'postgresql' ? sql({ dialect: postgresqlDialect(MySQL) })
    : name === 'mysql' ? sql({ dialect: MySQL }) : python());
  const attributesOf = (text) => EditorView.contentAttributes.of({ 'aria-label': text, 'aria-describedby': 'ws-editor-hint' });
  const slots = { language: new Compartment(), indent: new Compartment(), attributes: new Compartment() };
  const view = new EditorView({
    parent,
    state: EditorState.create({
      doc: doc || '',
      extensions: [
        basicSetup,
        keymap.of([indentWithTab]),
        slots.indent.of(indentUnit.of(indentFor(lang))),
        EditorState.tabSize.of(4),
        slots.language.of(languageOf(lang)),
        theme,
        syntaxHighlighting(highlight),
        slots.attributes.of(attributesOf(label)),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) onChange();
        }),
      ],
    }),
  });

  return {
    kind: 'codemirror',
    getValue: () => view.state.doc.toString(),
    setValue(text) {
      view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: text } });
    },
    setLang(next, nextLabel) {
      view.dispatch({ effects: [
        slots.language.reconfigure(languageOf(next)),
        slots.indent.reconfigure(indentUnit.of(indentFor(next))),
        slots.attributes.reconfigure(attributesOf(nextLabel || label)),
      ] });
    },
    focus: () => view.focus(),
    destroy: () => view.destroy(),
  };
}

// ── fallback ────────────────────────────────────────────────────────────────────────────────────────────────

export function textareaEditor(parent, { lang, doc, label, onChange }) {
  let unit = indentFor(lang);
  const area = document.createElement('textarea');
  area.className = 'ws-textarea';
  area.value = doc || '';
  area.spellcheck = false;
  area.setAttribute('autocapitalize', 'off');
  area.setAttribute('autocomplete', 'off');
  area.setAttribute('autocorrect', 'off');
  area.setAttribute('wrap', 'off');
  area.setAttribute('aria-label', label);
  area.setAttribute('aria-describedby', 'ws-editor-hint');

  // execCommand keeps the browser's undo history; setRangeText is the fallback where it is gone.
  const insert = (text) => {
    if (!document.execCommand || !document.execCommand('insertText', false, text)) {
      area.setRangeText(text, area.selectionStart, area.selectionEnd, 'end');
      onChange();
    }
  };

  let escaped = 0;      // Esc, then Tab: leave the editor instead of indenting (as in CodeMirror)
  area.addEventListener('keydown', (e) => {
    if (e.isComposing) return;
    if (e.key === 'Escape') {
      escaped = Date.now();
      return;
    }
    if (e.key === 'Tab' && !e.ctrlKey && !e.metaKey && !e.altKey) {
      if (Date.now() - escaped < 2000) return;
      e.preventDefault();
      const { selectionStart: start, selectionEnd: end, value } = area;
      if (start === end && !e.shiftKey) {
        insert(unit);
        return;
      }
      // Indent or outdent every line the selection touches.
      const from = value.lastIndexOf('\n', start - 1) + 1;
      const to = end > start && value[end - 1] === '\n' ? end - 1 : end;
      const lines = value.slice(from, to).split('\n');
      const changed = lines.map((line) => {
        if (!e.shiftKey) return unit + line;
        if (line.startsWith(unit)) return line.slice(unit.length);
        return line.replace(/^[ \t]{1,4}/, '');
      });
      area.setSelectionRange(from, to);
      insert(changed.join('\n'));
      area.setSelectionRange(from, from + changed.join('\n').length);
      return;
    }
    if (e.key === 'Enter' && !e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey) {
      e.preventDefault();
      const { selectionStart: start, value } = area;
      const lineStart = value.lastIndexOf('\n', start - 1) + 1;
      const before = value.slice(lineStart, start);
      let indent = before.match(/^[ \t]*/)[0];
      if (!SQL.has(lang) && /:\s*$/.test(before)) indent += unit;
      else if (SQL.has(lang) && /\(\s*$/.test(before)) indent += unit;
      insert('\n' + indent);
    }
  });
  area.addEventListener('input', onChange);
  parent.append(area);

  return {
    kind: 'textarea',
    getValue: () => area.value,
    setValue(text) {
      area.value = text;
    },
    setLang(next, nextLabel) {
      lang = next;
      unit = indentFor(next);
      if (nextLabel) area.setAttribute('aria-label', nextLabel);
    },
    focus: () => area.focus(),
    destroy: () => area.remove(),
  };
}
