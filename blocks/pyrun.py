"""Run a Python `class Solution` locally on LeetCode-format cases, in a separate process with a time limit.

Covers ordinary function problems: arguments and results that are plain JSON values, ListNode, TreeNode, or lists of
those, built and printed the way LeetCode's driver does (ported from the lc app). Not covered, and reported by
plan() as a reason instead of being guessed at: design-class problems, problems LeetCode judges with its own driver
(cycles, node references, interactive APIs), other node types, and problems with several right answers.

    plan(slug, meta)                      -> (spec, "") or (None, why it only runs on LeetCode)
    run(code, spec, inputs)               -> one {"out" | "error" | "tle", "stdout"} per input
    outputs_match(got, expected, ...)     -> LeetCode's comparison for a printed answer
    with_alias(code, method)              -> the code with lc's `solve` stub name bound to LeetCode's method name

This file is also the child process: `python pyrun.py` reads {"code", "spec", "inputs"} on stdin and writes one JSON
line per case. It imports nothing but the standard library.
"""
from __future__ import annotations

import ast
import collections
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

CASE_LIMIT = 6.0        # seconds per case before Time Limit Exceeded
MAX_OUTPUT = 20_000     # characters of a printed answer or of stdout kept per case

# Functions LeetCode judges with a plain driver although their metaData is marked manual.
PLAIN_MANUAL = {"number-of-islands", "search-a-2d-matrix-ii", "merge-in-between-linked-lists"}
# Answers LeetCode accepts in any order even where the statement does not say so.
UNORDERED = {"word-search-ii", "pacific-atlantic-water-flow", "generate-parentheses", "palindrome-partitioning",
             "n-queens", "permutations", "permutations-ii", "letter-combinations-of-a-phone-number",
             "restore-ip-addresses", "word-break-ii", "remove-invalid-parentheses", "expression-add-operators",
             "path-sum-ii", "binary-tree-paths", "all-paths-from-source-to-target", "minimum-height-trees",
             "top-k-frequent-elements", "k-closest-points-to-origin", "repeated-dna-sequences",
             "find-all-anagrams-in-a-string", "find-all-numbers-disappeared-in-an-array",
             "find-all-duplicates-in-an-array"}
# Answers where the order inside each item does not matter either (3Sum's triplets, Group Anagrams' groups).
DEEP_UNORDERED = {"group-anagrams", "3sum", "4sum", "subsets", "subsets-ii", "combinations", "combination-sum",
                  "combination-sum-ii", "combination-sum-iii", "critical-connections-in-a-network", "accounts-merge"}
# Problems with several right answers, or whose answer is read back from an argument in a special way: a local
# mismatch proves nothing.
MANY_ANSWERS = {"longest-palindromic-substring", "minimum-remove-to-make-valid-parentheses", "reorganize-string",
                "course-schedule-ii", "alien-dictionary", "convert-sorted-array-to-binary-search-tree",
                "delete-node-in-a-bst", "insert-into-a-binary-search-tree", "longest-duplicate-substring",
                "smallest-sufficient-team", "find-k-pairs-with-smallest-sums", "find-peak-element",
                "sort-characters-by-frequency", "custom-sort-string", "remove-duplicates-from-sorted-array",
                "remove-duplicates-from-sorted-array-ii", "remove-element", "find-duplicate-subtrees"}

_SCALARS = {"integer", "long", "double", "string", "character", "boolean", "void"}
_NODES = {"listnode": "list", "treenode": "tree"}

PRELUDE = '''
import sys, os, math, collections, heapq, bisect, itertools, functools, string, re, random, operator, copy, array
import statistics, fractions, decimal
from typing import *
from collections import *
from heapq import *
from bisect import *
from itertools import *
from functools import *
from math import *
from string import *
from builtins import pow
import bisect, heapq, math, string, re

class ListNode:
    def __init__(self, val=0, next=None):
        self.val = val
        self.next = next

class TreeNode:
    def __init__(self, val=0, left=None, right=None):
        self.val = val
        self.left = left
        self.right = right
'''


# ───────────────────────── what to call, from metaData ─────────────────────────

def _kind(type_name) -> str | None:
    """A metaData type as what the driver builds: raw | list | tree | lists | trees | void; None if unknown."""
    t = re.sub(r"\s+", "", str(type_name or "")).lower()
    depth = 0
    while True:
        m = re.fullmatch(r"list<(.*)>", t)
        if m:
            t = m.group(1)
        elif t.endswith("[]"):
            t = t[:-2]
        else:
            break
        depth += 1
    if t in _NODES:
        return _NODES[t] + "s" if depth == 1 else _NODES[t] if depth == 0 else None
    if t == "void":
        return "void" if depth == 0 else None
    return "raw" if t in _SCALARS else None


def plan(slug: str, meta: dict) -> tuple[dict | None, str]:
    """How to call the solution: {"method", "params": [kinds], "ret": kind, "out": index of the argument that
    carries a void function's answer}. Returns (None, reason) for a problem the local runner does not run."""
    if meta.get("systemdesign") or meta.get("classname"):
        return None, "a design-class problem"
    if not meta.get("name") or meta.get("params") is None:
        return None, "no function signature in LeetCode's metaData"
    if meta.get("manual") and slug not in PLAIN_MANUAL:
        return None, "LeetCode judges it with its own driver"
    params = [_kind(p.get("type")) for p in meta["params"]]
    ret = _kind((meta.get("return") or {}).get("type"))
    if ret is None or None in params or "void" in params:
        return None, "it uses a type the local runner does not build"
    out = int((meta.get("output") or {}).get("paramindex") or 0) if ret == "void" else None
    return {"method": meta["name"], "params": params, "ret": ret, "out": out}, ""


def with_alias(code: str, method: str) -> str:
    """lc's problem files name the method `solve`; LeetCode calls the real name. When class Solution has a `solve`
    of its own and no `method`, bind the real name to it after the code. Code that does not parse is left alone."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return code
    solution = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Solution"), None)
    names = {n.name for n in solution.body if isinstance(n, ast.FunctionDef)} if solution else set()
    bound = any(isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == f"Solution.{method}" for n in tree.body)
    if not method or "solve" not in names or method in names or bound:
        return code
    return code.rstrip() + f"\n\nSolution.{method} = Solution.solve\n"


# ───────────────────────── LeetCode's value format ─────────────────────────

def parse_value(s: str):
    """One LeetCode value ("[1,null,2]", "\\"abc\\"", "true", "2.50000") as Python; text that is not JSON as it is."""
    s = (s or "").strip()
    try:
        return json.loads(s)
    except ValueError:
        return s


def _is_tree(v) -> bool:
    return hasattr(v, "val") and hasattr(v, "left") and hasattr(v, "right")


def _is_list(v) -> bool:
    return hasattr(v, "val") and hasattr(v, "next") and not hasattr(v, "left")


def _tree_values(root) -> list:
    out, queue = [], collections.deque([root])
    while queue:
        node = queue.popleft()
        if len(out) > 2_000_000:
            raise RuntimeError("The returned tree is too big, or has a cycle.")
        out.append(None if node is None else node.val)
        if node is not None:
            queue.extend((node.left, node.right))
    while out and out[-1] is None:
        out.pop()
    return out


def _list_values(head) -> list:
    out, seen = [], set()
    while head is not None:
        if id(head) in seen:
            raise RuntimeError("Found cycle in the ListNode")
        seen.add(id(head))
        out.append(head.val)
        head = head.next
    return out


def format_value(v, kind: str = "raw") -> str:
    """A returned value in LeetCode's output format."""
    if v is None:
        return "[]" if kind in ("tree", "list") else "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return f"{v:.5f}" if v == v and abs(v) != float("inf") else str(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if _is_tree(v):
        return format_value(_tree_values(v))
    if _is_list(v):
        return format_value(_list_values(v))
    if isinstance(v, dict):
        return json.dumps(v, default=str, separators=(",", ":"))
    if hasattr(v, "__iter__"):
        inner = {"lists": "list", "trees": "tree"}.get(kind, "raw")
        items = sorted(v) if isinstance(v, (set, frozenset)) else list(v)
        return "[" + ",".join(format_value(x, inner) for x in items) + "]"
    return str(v)


# ───────────────────────── comparing ─────────────────────────

def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _canon(v, tol: float):
    """A sort key that treats numbers within tol as equal (lists of doubles in "any order" answers)."""
    if _is_num(v):
        return ("n", round(v / tol) * tol if isinstance(v, float) else v)
    if isinstance(v, list):
        return ("l", tuple(_canon(x, tol) for x in v))
    return ("s", json.dumps(v, sort_keys=True, default=str))


def _equal(a, b, unordered: bool = False, deep: bool = False, tol: float = 1e-5) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if _is_num(a) and _is_num(b):
        return a == b if isinstance(a, int) and isinstance(b, int) else abs(a - b) <= tol * max(1.0, abs(b))
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return False
        if deep:
            a = [sorted(x, key=lambda y: _canon(y, tol)) if isinstance(x, list) else x for x in a]
            b = [sorted(x, key=lambda y: _canon(y, tol)) if isinstance(x, list) else x for x in b]
        if unordered or deep:
            a, b = sorted(a, key=lambda y: _canon(y, tol)), sorted(b, key=lambda y: _canon(y, tol))
        return all(_equal(x, y, tol=tol) for x, y in zip(a, b))
    return a == b


def outputs_match(got: str, expected: str, unordered: bool = False, deep: bool = False) -> bool:
    """Is the printed answer `got` the expected one? Doubles to 1e-5; lists in any order when `unordered`; also the
    order inside each item when `deep`."""
    g, e = parse_value(got), parse_value(expected)
    if g == got.strip() and e == expected.strip():             # neither is JSON: text such as "No intersection"
        return re.sub(r"\s+", "", got) == re.sub(r"\s+", "", expected)
    return _equal(g, e, unordered=unordered or deep, deep=deep)


# ───────────────────────── the parent side ─────────────────────────

def run(code: str, spec: dict, inputs: list[str], case_limit: float = CASE_LIMIT) -> list[dict]:
    """Run the solution on each input (LeetCode's newline-separated arguments). One result per input, in order:
    {"out": printed answer, "stdout": str} | {"error": message, "stdout": str} | {"tle": True}.
    A compile error, or an exception while the code loads, is the same error on every input."""
    request = json.dumps({"code": code, "spec": spec, "inputs": inputs, "limit": case_limit})
    env = {k: v for k, v in os.environ.items() if not k.startswith("LEETCODE_")}
    proc = subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve())], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                            cwd=tempfile.gettempdir(), start_new_session=True)
    try:
        out, err = proc.communicate(request, timeout=case_limit * len(inputs) + 5)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
    by_case, load_error = {}, None
    for line in out.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue                                           # a stray write to the real stdout, not a result
        if "load" in event:
            load_error = event["load"]
        elif "i" in event:
            by_case[event["i"]] = {k: v for k, v in event.items() if k != "i"}
    if load_error is not None:
        return [{"error": load_error, "stdout": ""} for _ in inputs]
    results = []
    for i in range(len(inputs)):
        if i in by_case:
            results.append(by_case[i])
        elif results and ("tle" in results[-1] or "skipped" in results[-1]):
            results.append({"skipped": True})                  # the run stopped at the case that timed out
        elif proc.returncode in (0, None, -9):
            results.append({"tle": True})
        else:
            tail = (err or "").strip().splitlines()[-1:] or [f"exit code {proc.returncode}"]
            results.append({"error": f"The interpreter stopped: {tail[0][:300]}", "stdout": ""})
    return results


# ───────────────────────── the child process ─────────────────────────

def _build_tree(ns: dict, values):
    if not isinstance(values, list) or not values or values[0] is None:
        return None
    node_type = ns["TreeNode"]
    root = node_type(values[0])
    queue, k = collections.deque([root]), 1
    while queue and k < len(values):
        node = queue.popleft()
        if values[k] is not None:
            node.left = node_type(values[k])
            queue.append(node.left)
        k += 1
        if k < len(values) and values[k] is not None:
            node.right = node_type(values[k])
            queue.append(node.right)
        k += 1
    return root


def _build_list(ns: dict, values):
    nodes = [ns["ListNode"](v) for v in (values if isinstance(values, list) else [])]
    for a, b in zip(nodes, nodes[1:]):
        a.next = b
    return nodes[0] if nodes else None


def _build(ns: dict, value, kind: str):
    if kind == "tree":
        return _build_tree(ns, value)
    if kind == "list":
        return _build_list(ns, value)
    if kind in ("trees", "lists"):
        return [_build(ns, x, kind[:-1]) for x in (value or [])]
    return value


def _call(ns: dict, spec: dict, text: str) -> str:
    """Run one case the way LeetCode's driver does; returns the answer in LeetCode's format."""
    values = [parse_value(line) for line in text.split("\n")] if text.strip() else []
    params = spec["params"]
    if len(values) != len(params):
        raise ValueError(f"The case has {len(values)} arguments, the function takes {len(params)}.")
    args = [_build(ns, v, params[k]) for k, v in enumerate(values)]
    ret = getattr(ns["Solution"](), spec["method"])(*args)
    if spec["ret"] == "void":
        return format_value(args[spec["out"]], params[spec["out"]])
    return format_value(ret, spec["ret"])


def _describe(exc: BaseException, lines: list[str]) -> str:
    """An exception as LeetCode shows it: its type and message, then the line of the solution it came from."""
    msg = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    if isinstance(exc, SyntaxError):
        return msg + (f"\nLine {exc.lineno}: {(exc.text or '').strip()}" if exc.lineno else "")
    tb, line = exc.__traceback__, None
    while tb is not None:
        if tb.tb_frame.f_code.co_filename == "Solution.py":
            line = tb.tb_lineno
        tb = tb.tb_next
    if line and 0 < line <= len(lines):
        msg += f"\nLine {line}: {lines[line - 1].strip()}"
    return msg


def child() -> None:
    """Read the request on stdin, run each case in a thread with a deep stack, write one JSON line per case."""
    request = json.loads(sys.stdin.read())
    spec, real = request["spec"], sys.stdout

    def emit(event: dict) -> None:
        real.write(json.dumps(event, default=str) + "\n")
        real.flush()

    ns: dict = {"__name__": "__main__"}
    exec(PRELUDE, ns)
    lines = request["code"].split("\n")
    sys.stdout = io.StringIO()
    try:
        exec(compile(request["code"], "Solution.py", "exec"), ns)
        if "Solution" not in ns:
            raise NameError("The code defines no class Solution.")
        if not callable(getattr(ns["Solution"], spec["method"], None)):
            raise AttributeError(f"class Solution has no method '{spec['method']}'")
    except BaseException as e:                                 # the learner's code: anything can come out of it
        emit({"load": _describe(e, lines)})
        return
    for size in (512, 64):                                     # megabytes of stack for deep recursion
        try:
            threading.stack_size(size * 1024 * 1024)
            break
        except (ValueError, RuntimeError):
            continue
    sys.setrecursionlimit(200_000)
    for i, text in enumerate(request["inputs"]):
        result: dict = {"i": i}
        printed = sys.stdout = io.StringIO()

        def work() -> None:
            try:
                result["out"] = _call(ns, spec, text)[:MAX_OUTPUT]
            except BaseException as e:                         # reported to the learner as the case's error
                result["error"] = _describe(e, lines)

        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        worker.join(request["limit"])
        if worker.is_alive():
            emit({"i": i, "tle": True})
            os._exit(0)                                        # the case is still running: nothing after it can
        result["stdout"] = printed.getvalue()[:MAX_OUTPUT]
        emit(result)


if __name__ == "__main__":
    child()
