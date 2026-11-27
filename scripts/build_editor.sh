#!/usr/bin/env bash
# Builds blocks/static/vendor/codemirror.js: CodeMirror 6 as ONE self-contained ES module, so the workspace's
# editor works offline and the app needs no build step at run time. Run it once (and again to upgrade):
#
#     scripts/build_editor.sh
#
# Needs node + npm and network access to the npm registry. Nothing is installed into the repository: the packages
# go to a temporary directory that is removed afterwards. The output file is committed.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/blocks/static/vendor/codemirror.js"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/blocks-editor.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

cd "$WORK"
cat > package.json <<'JSON'
{
  "name": "blocks-editor-bundle",
  "private": true,
  "type": "module",
  "dependencies": {
    "codemirror": "6.0.2",
    "@codemirror/state": "^6.5.0",
    "@codemirror/view": "^6.36.0",
    "@codemirror/commands": "^6.8.0",
    "@codemirror/language": "^6.11.0",
    "@codemirror/lang-sql": "^6.8.0",
    "@codemirror/lang-python": "^6.1.7",
    "@lezer/highlight": "^1.2.1"
  },
  "devDependencies": {
    "esbuild": "^0.25.0"
  }
}
JSON

# The entry re-exports exactly what blocks/static/js/workspace-editor.js uses.
cat > entry.js <<'JS'
export { basicSetup } from "codemirror";
export { EditorState, Compartment } from "@codemirror/state";
export { EditorView, keymap } from "@codemirror/view";
export { indentWithTab } from "@codemirror/commands";
export { indentUnit, HighlightStyle, syntaxHighlighting } from "@codemirror/language";
export { sql, MySQL } from "@codemirror/lang-sql";
export { python } from "@codemirror/lang-python";
export { tags } from "@lezer/highlight";
JS

npm install --no-audit --no-fund --loglevel=error
mkdir -p "$(dirname "$OUT")"
VERSIONS="$(node -e '
const fs = require("fs");
const names = ["codemirror", "@codemirror/state", "@codemirror/view", "@codemirror/commands", "@codemirror/language",
               "@codemirror/lang-sql", "@codemirror/lang-python", "@lezer/highlight"];
console.log(names.map(n => n + "@" + JSON.parse(fs.readFileSync("node_modules/" + n + "/package.json")).version).join(", "));
')"
npx esbuild entry.js --bundle --format=esm --target=es2022 --minify --legal-comments=none \
  --banner:js="/* CodeMirror 6 (MIT, https://codemirror.net), bundled by scripts/build_editor.sh. Do not edit. $VERSIONS */" \
  --outfile="$OUT"
echo "wrote $OUT ($(wc -c < "$OUT" | tr -d ' ') bytes): $VERSIONS"
