"""The workspace files: one per problem, workspace/<track>/<num>. <title>.<ext>, in the lc app's format.

    -- @lc slug=combine-two-tables
    -- 175. Combine Two Tables (Easy) · https://leetcode.com/problems/combine-two-tables/

    -- @lc code=start
    select ...
    -- @lc code=end

Only the region between the two code markers is the solution; everything else in the file is kept as it is, so
files written by the lc app drop in. `problem` is a row of the problem table (a dict).

A SQL file records its dialect in a header line, `-- @lc lang=postgresql` (CONTRACT section 9). A SQL file without
that line is MySQL: the files imported from the lc app. A SQL problem can always be written in PostgreSQL here, also
when LeetCode offers it in MySQL only: `langs` is what LeetCode accepts, `local_langs` what can be written and run.

The help used in the current sitting on a problem is a header line too, `-- @lc help=hint` (`# @lc help=hint` in a
Python file): written when a hint is opened, removed after an accepted attempt that counts (judge.py). No line: none.
"""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path

from . import config, grades
from .db import jload

_REGION = re.compile(r"(@lc code=start[^\n]*\n)(.*?)(\n[^\n]*@lc code=end)", re.S)
_LANG = re.compile(r"@lc lang=([a-z0-9]+)")
_HELP = re.compile(r"@lc help=([a-z]*)")
_COMMENT = {".sql": "--", ".py": "#"}
_DIFFICULTY = {"E": "Easy", "M": "Medium", "H": "Hard"}
# The starting code of a dialect LeetCode has none for on a problem: the first line of LeetCode's own PostgreSQL code.
_LOCAL_SNIPPET = {"postgresql": "-- Write your PostgreSQL query statement below\n"}


def problem_url(slug: str) -> str:
    return f"https://leetcode.com/problems/{slug}/"


def langs(problem: dict) -> list[str]:
    """The languages LeetCode accepts the problem in (its Run and Submit): for SQL the dialects it offers for it,
    PostgreSQL first (MySQL alone for the few problems LeetCode has in MySQL only); otherwise the track's language."""
    if problem["track"] != "sql":
        return [config.TRACK_LANG[problem["track"]]]
    offered = {s.get("langSlug") for s in jload(problem["snippets"], [])}
    return [d for d in config.SQL_DIALECTS if d in offered] or ["mysql"]


def local_langs(problem: dict) -> list[str]:
    """The languages the problem can be written in and run here: for SQL the dialects LeetCode offers plus
    PostgreSQL, which always runs on the app's own PostgreSQL (the tables are built from each example), PostgreSQL
    first; otherwise the track's language. A dialect here that `langs` lacks runs locally only: LeetCode has no
    judge for it on this problem, so its Run and Submit refuse it."""
    if problem["track"] != "sql":
        return langs(problem)
    usable = set(langs(problem)) | {config.TRACK_LANG["sql"]}
    return [d for d in config.SQL_DIALECTS if d in usable]


def default_lang(problem: dict) -> str:
    """The language a new file starts in: the track's, so PostgreSQL for every SQL problem (also one LeetCode offers
    in MySQL only)."""
    return local_langs(problem)[0]


def snippet(problem: dict, lang: str | None = None) -> str:
    """LeetCode's starting code in `lang` (the problem's default language when not given). A SQL dialect LeetCode has
    no code for on this problem (PostgreSQL on a MySQL-only one) starts from LeetCode's usual first line for it;
    otherwise '' when it has none."""
    lang = lang or default_lang(problem)
    found = next((s.get("code") or "" for s in jload(problem["snippets"], []) if s.get("langSlug") == lang), None)
    if found is None:
        return _LOCAL_SNIPPET.get(lang, "") if problem["track"] == "sql" else ""
    return found


def path_for(problem: dict) -> Path:
    """The problem's file: an existing '<num>. *' file anywhere under the track's folder whose header names this
    slug (files can be moved into sub-folders), else the default place for a new one."""
    ext = config.TRACK_EXT[problem["track"]]
    folder = config.WORKSPACE / problem["track"]
    for existing in sorted(folder.rglob(f"{problem['num']}. *{ext}")):
        hidden = any(part.startswith(".") for part in existing.relative_to(folder).parts)
        named = re.search(r"@lc slug=([a-z0-9-]+)", existing.read_text(encoding="utf-8"))
        if not hidden and (named is None or named.group(1) == problem["slug"]):
            return existing
    title = re.sub(r'[\\/:*?"<>|]', "", problem["title"]).strip()
    return folder / f"{problem['num']}. {title}{ext}"


def relative(path: Path) -> str:
    """The path as the API shows it: from the repository root ('workspace/sql/175. Combine Two Tables.sql')."""
    return path.relative_to(config.WORKSPACE.parent).as_posix()


def read_lang(problem: dict) -> str | None:
    """The language of the problem's file; None when there is no file yet. A SQL file says it in its header
    (`@lc lang=`); one that does not is MySQL."""
    path = path_for(problem)
    if not path.is_file():
        return None
    if problem["track"] != "sql":
        return config.TRACK_LANG[problem["track"]]
    named = _LANG.search(_header(path.read_text(encoding="utf-8")))
    return named.group(1) if named else "mysql"


def lang_of(problem: dict) -> str:
    """The language the problem is being written in: its file's, or the default when there is no file yet."""
    return read_lang(problem) or default_lang(problem)


def _header(text: str) -> str:
    """The file's text above the solution region: where the `@lc` header lines are."""
    m = _REGION.search(text)
    return text[:m.start()] if m else text


def _with_lang(text: str, mark: str, lang: str, new: bool) -> str:
    """The file's text with its header saying `lang`. An existing file that says nothing is MySQL, and stays as it
    is when `lang` is mysql."""
    head = _header(text)
    named = _LANG.search(head)
    if named:
        return text[:named.start(1)] + lang + text[named.end(1):]
    if lang == "mysql" and not new:
        return text
    line = f"{mark} @lc lang={lang}\n"
    slug = re.search(r"^[^\n]*@lc slug=[^\n]*\n", head, re.M)
    at = slug.end() if slug else 0
    return text[:at] + line + text[at:]


def read_code(problem: dict) -> str | None:
    """The solution region of the problem's file; None when there is no file yet."""
    path = path_for(problem)
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    m = _REGION.search(text)
    return m.group(2) if m else "\n".join(line for line in text.split("\n") if "@lc " not in line)


def write_code(problem: dict, code: str, lang: str | None = None) -> Path:
    """Put `code` into the solution region, keeping the rest of the file; create the file on first save. For SQL
    the header records the dialect: `lang` when given, else what the file already says (a new file: the problem's
    default)."""
    path = path_for(problem)
    code = code.rstrip("\n")
    mark = _COMMENT[path.suffix]
    exists = path.is_file()
    text = path.read_text(encoding="utf-8") if exists else ""
    m = _REGION.search(text)
    if m:
        text = text[:m.start(2)] + code + text[m.end(2):]
    else:                                                      # a new file, or one without markers (all of it code)
        head = [line for line in text.split("\n") if "@lc " in line] or [
            f"{mark} @lc slug={problem['slug']}",
            f"{mark} {problem['num']}. {problem['title']} ({_DIFFICULTY.get(problem['diff'], 'Medium')})"
            f" · {problem_url(problem['slug'])}"]
        text = "\n".join(head) + f"\n\n{mark} @lc code=start\n{code}\n{mark} @lc code=end\n"
    if problem["track"] == "sql" and (lang or not exists):
        text = _with_lang(text, mark, lang or default_lang(problem), not exists)
    _write(path, text)
    return path


def _write(path: Path, text: str) -> None:
    """Replace the file's text in one step (a temporary file renamed over it: two saves may overlap)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def read_help(problem: dict) -> str:
    """The help used so far in the current sitting on the problem, as its file's header records it (`@lc help=hint`):
    one of grades.HELP; '' when the file records none, records something else, or does not exist yet."""
    path = path_for(problem)
    if not path.is_file():
        return ""
    named = _HELP.search(_header(path.read_text(encoding="utf-8")))
    return named.group(1) if named and named.group(1) in grades.HELP else ""


def write_help(problem: dict, help: str) -> None:
    """Record `help` (one of grades.HELP) in the file's header, after its slug and dialect lines, or remove the line
    when `help` is ''. A problem without a file gets one, holding the starting code, when there is help to record;
    none is created to record none. ValueError for anything else."""
    if help not in grades.HELP:
        raise ValueError(f"Unknown help {help!r}; expected one of {', '.join(h for h in grades.HELP if h)} or nothing.")
    path = path_for(problem)
    if not path.is_file():
        if not help:
            return
        write_code(problem, snippet(problem, lang_of(problem)))
    text = path.read_text(encoding="utf-8")
    head = _header(text)
    named = _HELP.search(head)
    if named and help:
        text = text[:named.start(1)] + help + text[named.end(1):]
    elif named:                                                # the whole line goes
        start = text.rfind("\n", 0, named.start()) + 1
        end = text.find("\n", named.end())
        text = text[:start] + (text[end + 1:] if end >= 0 else "")
    elif help:
        after = list(re.finditer(r"^[^\n]*@lc (?:slug|lang)=[^\n]*\n", head, re.M))
        at = after[-1].end() if after else 0
        text = text[:at] + f"{_COMMENT[path.suffix]} @lc help={help}\n" + text[at:]
    else:
        return
    _write(path, text)
