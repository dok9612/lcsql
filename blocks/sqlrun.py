"""Run a MySQL-dialect query locally, on SQLite, against one example's tables.

LeetCode runs MySQL. Here the query is rewritten for SQLite (strings, `/`, INTERVAL arithmetic, IF(), LEFT()/RIGHT(),
GROUP_CONCAT(... ORDER BY ... SEPARATOR ...), parenthesised UNION parts, DELETE t1 FROM ..., CREATE FUNCTION) and
MySQL's functions are added to SQLite with MySQL's behaviour. Text columns compare case-insensitively, like MySQL's
default collation. Ported from the lc app.

    run(query, data)                     -> {"headers": [...], "values": [[...]]} or {"error": str, "symptom": tag}
    parse_table(text)                    -> the expected table printed in a statement's Output section
    is_ordered(content)                  -> does the statement fix the row order
    results_match(got, expected, ordered)
    symptoms(got, expected, ordered)     -> the failure tags of CONTRACT section 6
"""
from __future__ import annotations

import calendar
import datetime as dt
import json
import math
import random
import re
import sqlite3
import time
from collections import Counter
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation

TIME_LIMIT = 5.0        # seconds per case
MAX_ROWS = 10_000       # a result larger than this on example tables is a runaway join


class SqlError(Exception):
    """The query cannot be run; `symptom` says why (syntax_error, runtime_error, time_limit, unsupported)."""

    def __init__(self, message: str, symptom: str = "runtime_error"):
        super().__init__(message)
        self.symptom = symptom


def _unsupported(what: str) -> SqlError:
    return SqlError(f"{what} cannot be run locally (the local runner translates MySQL to SQLite). Run it on LeetCode.",
                    "unsupported")


# ───────────────────────── tokens ─────────────────────────

_TOKEN = re.compile(r"""
 (?P<ws>\s+)
|(?P<com>--(?:[ \t\r][^\n]*)?(?=\n|$)|\#[^\n]*|/\*.*?\*/)
|(?P<str>'(?:[^'\\]|\\.|'')*'|"(?:[^"\\]|\\.|"")*")
|(?P<bq>`(?:[^`]|``)*`)
|(?P<num>(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?)
|(?P<word>@{0,2}[A-Za-z_\u0080-￿][\w$\u0080-￿]*)
|(?P<op><=>|<=|>=|<>|!=|:=|\|\||&&|<<|>>|[-+*/%=<>(),.;!~^&|?{}\[\]])
""", re.X | re.S)

_MYSQL_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "b": "\b", "Z": "\x1a", "\\": "\\", "'": "'", '"': '"'}
_COMPARISONS = {"=", "<", ">", "<=", ">=", "<>", "!="}


def tokens(sql: str) -> list[list[str]]:
    """The query as [kind, text] pairs: ws, com, str, bq, num, word, op (and raw, for text this module inserts)."""
    out, k = [], 0
    while k < len(sql):
        m = _TOKEN.match(sql, k)
        if not m:
            out.append(["op", sql[k]])
            k += 1
            continue
        out.append([m.lastgroup, m.group()])
        k = m.end()
    return out


def _string(tok: str) -> str:
    """A MySQL string literal ('...' or "...", backslash escapes) as an SQLite one ('...', quotes doubled)."""
    quote, body, out, k = tok[0], tok[1:-1], "", 0
    while k < len(body):
        ch = body[k]
        if ch == "\\" and k + 1 < len(body):
            nxt = body[k + 1]
            out += ("\\" + nxt) if nxt in "%_" else _MYSQL_ESCAPES.get(nxt, nxt)
            k += 2
        elif ch == quote and body[k + 1:k + 2] == quote:
            out += quote
            k += 2
        else:
            out += ch
            k += 1
    return "'" + out.replace("'", "''") + "'"


def _next(t: list, k: int) -> int:
    """The index of the next token that is not whitespace."""
    k += 1
    while k < len(t) and t[k][0] == "ws":
        k += 1
    return k


def _prev(t: list, k: int) -> int:
    k -= 1
    while k >= 0 and t[k][0] == "ws":
        k -= 1
    return k


def _word(t: list, k: int) -> str:
    """The keyword at k, upper-cased ('' when k is not a word)."""
    return t[k][1].upper() if 0 <= k < len(t) and t[k][0] == "word" else ""


def _is_op(t: list, k: int, text: str) -> bool:
    return 0 <= k < len(t) and t[k][0] == "op" and t[k][1] == text


def _close(t: list, k: int) -> int:
    """The index of the ")" matching the "(" at k."""
    depth = 0
    for j in range(k, len(t)):
        if t[j][0] == "op" and t[j][1] == "(":
            depth += 1
        elif t[j][0] == "op" and t[j][1] == ")":
            depth -= 1
            if depth == 0:
                return j
    raise SqlError("Unbalanced parentheses in the query.", "syntax_error")


def _open(t: list, k: int) -> int:
    """The index of the "(" matching the ")" at k."""
    depth = 0
    for j in range(k, -1, -1):
        if t[j][0] == "op" and t[j][1] == ")":
            depth += 1
        elif t[j][0] == "op" and t[j][1] == "(":
            depth -= 1
            if depth == 0:
                return j
    raise SqlError("Unbalanced parentheses in the query.", "syntax_error")


def _split_commas(toks: list) -> list[list]:
    """A token list split at its top-level commas."""
    out, cur, depth = [], [], 0
    for tok in toks:
        if tok[0] == "op" and tok[1] in "([":
            depth += 1
        elif tok[0] == "op" and tok[1] in ")]":
            depth -= 1
        if depth == 0 and tok[0] == "op" and tok[1] == ",":
            out.append(cur)
            cur = []
        else:
            cur.append(tok)
    out.append(cur)
    return out


def _strip(toks: list) -> list:
    a, b = 0, len(toks)
    while a < b and toks[a][0] == "ws":
        a += 1
    while b > a and toks[b - 1][0] == "ws":
        b -= 1
    return toks[a:b]


def _args(t: list, a: int, b: int) -> list[list]:
    """The arguments between the parentheses at a and b, each stripped."""
    return [_strip(x) for x in _split_commas(t[a + 1:b])]


def _call(name: str, *args) -> list:
    """Tokens for name(arg, ...); an argument is a token list or raw text."""
    out = [["word", name], ["op", "("]]
    for k, a in enumerate(args):
        if k:
            out += [["op", ","], ["ws", " "]]
        out += a if isinstance(a, list) else [["raw", a]]
    return out + [["op", ")"]]


def _literal(s: str) -> list:
    return [["str", "'" + s.replace("'", "''") + "'"]]


def _top_word(toks: list, word: str) -> int | None:
    """The index of `word` outside any parentheses, or None."""
    depth = 0
    for j, x in enumerate(toks):
        if x[0] == "op" and x[1] == "(":
            depth += 1
        elif x[0] == "op" and x[1] == ")":
            depth -= 1
        elif depth == 0 and x[0] == "word" and x[1].upper() == word:
            return j
    return None


def _join(t: list) -> str:
    return "".join(x[1] for x in t)


# ───────────────────────── MySQL -> SQLite ─────────────────────────

_NOT_A_FUNCTION = {"AND", "OR", "NOT", "IN", "EXISTS", "SELECT", "WHERE", "ON", "FROM", "AS", "WHEN", "THEN", "ELSE",
                   "BY", "HAVING", "JOIN", "UNION", "ALL", "ANY", "SOME", "VALUES", "SET", "IS", "LIKE", "BETWEEN",
                   "CASE", "RETURN", "USING", "OVER", "WITH", "INTERVAL"}

_CAST_TYPES = {"SIGNED": "INTEGER", "UNSIGNED": "INTEGER", "INTEGER": "INTEGER", "INT": "INTEGER", "DOUBLE": "REAL",
               "FLOAT": "REAL", "REAL": "REAL", "CHAR": "TEXT", "VARCHAR": "TEXT", "NCHAR": "TEXT", "BINARY": "TEXT",
               "JSON": "TEXT"}

# MySQL function -> the function this module registers in SQLite ('' drops the name and keeps the parentheses)
_RENAME = {
    "IF": "m_if", "LEFT": "m_left", "RIGHT": "m_right", "CONCAT": "m_concat", "CONCAT_WS": "m_concat_ws",
    "GREATEST": "m_greatest", "LEAST": "m_least", "SUBSTRING": "m_substr", "SUBSTR": "m_substr", "MID": "m_substr",
    "SUBSTRING_INDEX": "m_substring_index", "LOCATE": "m_locate", "LPAD": "m_lpad", "RPAD": "m_rpad",
    "REPEAT": "m_repeat", "REVERSE": "m_reverse", "SPACE": "m_space", "CHAR_LENGTH": "m_char_length",
    "CHARACTER_LENGTH": "m_char_length", "LENGTH": "m_length", "UCASE": "upper", "LCASE": "lower",
    "FLOOR": "m_floor", "CEIL": "m_ceil", "CEILING": "m_ceil", "POW": "m_pow", "POWER": "m_pow", "SQRT": "m_sqrt",
    "LOG": "m_log", "LOG2": "m_log2", "LOG10": "m_log10", "LN": "m_ln", "EXP": "m_exp", "SIGN": "m_sign",
    "MOD": "m_mod", "TRUNCATE": "m_truncate", "PI": "m_pi", "RAND": "m_rand", "ROUND": "m_round",
    "DATEDIFF": "m_datediff", "DATE_FORMAT": "m_date_format", "YEAR": "m_year", "MONTH": "m_month",
    "DAY": "m_day", "DAYOFMONTH": "m_day", "DAYOFWEEK": "m_dayofweek", "WEEKDAY": "m_weekday",
    "DAYNAME": "m_dayname", "MONTHNAME": "m_monthname", "QUARTER": "m_quarter", "WEEK": "m_week",
    "WEEKOFYEAR": "m_weekofyear", "DAYOFYEAR": "m_dayofyear", "LAST_DAY": "m_last_day", "TO_DAYS": "m_to_days",
    "NOW": "m_now", "CURDATE": "m_curdate", "CURRENT_DATE": "m_curdate", "SYSDATE": "m_now",
    "STR_TO_DATE": "m_str_to_date", "UNIX_TIMESTAMP": "m_unix_timestamp", "FROM_UNIXTIME": "m_from_unixtime",
    "TIME_TO_SEC": "m_time_to_sec", "SEC_TO_TIME": "m_sec_to_time", "TIMEDIFF": "m_timediff", "HOUR": "m_hour",
    "MINUTE": "m_minute", "SECOND": "m_second", "DATE": "m_date", "ISNULL": "m_isnull", "FIELD": "m_field",
    "FIND_IN_SET": "m_find_in_set", "REGEXP_LIKE": "m_regexp_like", "REGEXP_REPLACE": "m_regexp_replace",
    "REGEXP_SUBSTR": "m_regexp_substr", "REGEXP_INSTR": "m_regexp_instr", "FORMAT": "m_format", "ASCII": "m_ascii",
    "ANY_VALUE": "", "TRIM": "trim",
}
_MYSQL_NAME = {v: k for k, v in reversed(_RENAME.items()) if v.startswith("m_")}    # the first spelling wins


def _operand_start(t: list, k: int) -> int:
    """The first token of the operand that ends at k (a column, a.col, a literal, f(...), (...))."""
    s = k
    if _is_op(t, k, ")"):
        s = _open(t, k)
        f = _prev(t, s)
        if f >= 0 and t[f][0] in ("word", "bq") and _word(t, f) not in _NOT_A_FUNCTION:
            s = f
    while True:
        dot = _prev(t, s)
        if _is_op(t, dot, ".") and t[_prev(t, dot)][0] in ("word", "bq"):
            s = _prev(t, dot)
        else:
            return s


def _signed(sign: str, amount: list) -> list:
    """Tokens for sign(amount)."""
    return [["raw", sign], ["op", "("]] + amount + [["op", ")"]]


def _rewrite_intervals(t: list) -> list:
    """DATE_ADD(d, INTERVAL n DAY), d + INTERVAL n DAY, ... -> m_date_add(d, n, 'DAY')."""
    k = 0
    while k < len(t):
        name = _word(t, k)
        if name in ("DATE_ADD", "DATE_SUB", "ADDDATE", "SUBDATE") and _is_op(t, _next(t, k), "("):
            a = _next(t, k)
            b = _close(t, a)
            args = _args(t, a, b)
            if len(args) == 2:
                sign = "-" if name in ("DATE_SUB", "SUBDATE") else ""
                if args[1] and _word(args[1], 0) == "INTERVAL":
                    amount, unit = args[1][1:-1], args[1][-1][1].upper()
                else:
                    amount, unit = args[1], "DAY"
                t[k:b + 1] = _call("m_date_add", args[0], _signed(sign, amount), _literal(unit))
        elif name == "INTERVAL" and (_is_op(t, _prev(t, k), "+") or _is_op(t, _prev(t, k), "-")):
            op = _prev(t, k)
            left_end = _prev(t, op)
            start = _operand_start(t, left_end)
            j = _next(t, k)                                    # the amount: a value, -value, or (...)
            if _is_op(t, j, "-"):
                j = _next(t, j)
            if _is_op(t, j, "("):
                j = _close(t, j)
            unit_at = _next(t, j)
            amount = _signed("-" if t[op][1] == "-" else "", t[_next(t, k):j + 1])
            t[start:unit_at + 1] = _call("m_date_add", t[start:left_end + 1], amount, _literal(_word(t, unit_at) or "DAY"))
            k = start
        k += 1
    return t


def _cast(value: list, type_toks: list) -> list | None:
    """CAST(value AS type) / CONVERT(value, type) for SQLite, or None when the type is left as written."""
    words = [x[1].upper() for x in type_toks if x[0] == "word"]
    name = words[0] if words else ""
    if name in ("DATE", "DATETIME", "TIME", "TIMESTAMP"):
        return _call({"DATE": "m_date", "TIME": "m_time"}.get(name, "m_datetime"), value)
    if name == "DECIMAL":                                      # DECIMAL(p, s) rounds to s places (no scale: 0)
        nums = [x[1] for x in type_toks if x[0] == "num"]
        return _call("m_round", value, [["raw", nums[1] if len(nums) > 1 else "0"]])
    if name in _CAST_TYPES:
        return [["word", "CAST"], ["op", "("]] + value + [["raw", f" AS {_CAST_TYPES[name]}"], ["op", ")"]]
    return None


def _group_concat(inner: list) -> list:
    """GROUP_CONCAT([DISTINCT] x [ORDER BY k [DESC], ...] [SEPARATOR s]) -> m_group_concat(x, s, distinct, k, desc, ...)."""
    body = _strip(inner)
    distinct = bool(body) and _word(body, 0) == "DISTINCT"
    if distinct:
        body = _strip(body[1:])
    sep = [["str", "','"]]
    at = _top_word(body, "SEPARATOR")
    if at is not None:
        sep, body = _strip(body[at + 1:]), body[:at]
    keys = []
    at = next((j for j in range(len(body) - 1) if _word(body, j) == "ORDER" and _word(body, _next(body, j)) == "BY"), None)
    if at is not None:
        order, body = body[_next(body, at) + 1:], body[:at]
        for part in _split_commas(order):
            part = _strip(part)
            desc = "0"
            if part and _word(part, len(part) - 1) in ("ASC", "DESC"):
                desc = "1" if _word(part, len(part) - 1) == "DESC" else "0"
                part = _strip(part[:-1])
            keys += [part, [["raw", desc]]]
    values = [_strip(x) for x in _split_commas(body)]
    value = values[0] if len(values) == 1 else _call("m_concat", *values)
    return _call("m_group_concat", value, sep, [["raw", "1" if distinct else "0"]], *keys)


def _rewrite_structures(t: list) -> list:
    """Functions whose MySQL syntax SQLite cannot parse: EXTRACT(x FROM d), POSITION(a IN b), TIMESTAMPDIFF(unit, ...),
    CAST(x AS DATE / SIGNED / DECIMAL(10,2)), CONVERT(x, type), GROUP_CONCAT(...), COUNT(DISTINCT a, b)."""
    k = 0
    while k < len(t):
        name, a = _word(t, k), _next(t, k)
        if not name or not _is_op(t, a, "("):
            k += 1
            continue
        b = _close(t, a)
        inner = t[a + 1:b]
        new = None
        if name == "EXTRACT" and _top_word(inner, "FROM") is not None:
            at = _top_word(inner, "FROM")
            new = _call("m_extract", _literal(_join(inner[:at]).strip().upper()), inner[at + 1:])
        elif name == "POSITION" and _top_word(inner, "IN") is not None:
            at = _top_word(inner, "IN")
            new = _call("m_locate", inner[:at], inner[at + 1:])
        elif name in ("TIMESTAMPDIFF", "TIMESTAMPADD"):
            args = _args(t, a, b)
            if args and len(args[0]) == 1 and args[0][0][0] == "word":
                new = _call("m_" + name.lower(), _literal(args[0][0][1].upper()), *args[1:])
        elif name == "CAST" and _top_word(inner, "AS") is not None:
            at = _top_word(inner, "AS")
            new = _cast(inner[:at], inner[at + 1:])
        elif name == "CONVERT":
            args = _args(t, a, b)
            if len(args) == 2:
                new = _cast(args[0], args[1])
        elif name == "GROUP_CONCAT":
            new = _group_concat(inner)
        elif name == "COUNT":
            body = _strip(inner)
            parts = _split_commas(_strip(body[1:])) if body and _word(body, 0) == "DISTINCT" else []
            if len(parts) > 1:
                new = [["word", "COUNT"], ["op", "("], ["word", "DISTINCT"], ["ws", " "]] \
                    + _call("m_tuple", *[_strip(p) for p in parts]) + [["op", ")"]]
        if new is not None:
            t[k:b + 1] = new
        k += 1
    return t


def _having_aliases(t: list) -> list:
    """SELECT SUM(unit) AS unit ... GROUP BY name HAVING unit >= 100: MySQL's HAVING means the alias, SQLite would
    take the column. Each such alias in HAVING becomes its expression."""
    k = 0
    while k < len(t):
        if _word(t, k) != "SELECT":
            k += 1
            continue
        depth, j, frm, grp, hav, end = 0, k + 1, None, None, None, len(t)
        while j < len(t):
            x = t[j]
            if x[0] == "op" and x[1] == "(":
                depth += 1
            elif x[0] == "op" and x[1] == ")":
                if depth == 0:
                    end = j
                    break
                depth -= 1
            elif depth == 0 and x[0] == "word":
                w = x[1].upper()
                if w == "FROM" and frm is None:
                    frm = j
                elif w == "GROUP" and frm is not None:
                    grp = j
                elif w == "HAVING" and frm is not None:
                    hav = j
                elif w in ("UNION", "SELECT"):
                    end = j
                    break
            j += 1
        if frm is None or hav is None:
            k += 1
            continue
        aliases = {}
        for item in _split_commas(t[k + 1:frm]):
            item = _strip(item)
            last = len(item) - 1
            if len(item) < 2 or item[last][0] not in ("word", "bq") or _word(item, last) in (
                    "END", "ASC", "DESC", "NULL", "TRUE", "FALSE", "DISTINCT"):
                continue
            p = _prev(item, last)
            expr = _strip(item[:p] if _word(item, p) == "AS" else item[:last])
            if len(expr) > 1 and not _is_op(item, p, "."):
                aliases[item[last][1].strip("`").lower()] = expr
        grouped = {x[1].strip("`").lower() for x in t[grp:hav] if x[0] in ("word", "bq")} if grp else set()
        stop = next((j for j in range(hav + 1, end) if _word(t, j) in ("ORDER", "LIMIT")), end)
        j = hav + 1
        while j < stop:
            name = t[j][1].strip("`").lower() if t[j][0] in ("word", "bq") else ""
            if name in aliases and name not in grouped and not _is_op(t, _prev(t, j), ".") \
                    and not _is_op(t, _next(t, j), "("):
                new = [["op", "("]] + aliases[name] + [["op", ")"]]
                t[j:j + 1] = new
                stop += len(new) - 1
                j += len(new)
            else:
                j += 1
        k += 1
    return t


def _fix_statement(t: list) -> list:
    t = _having_aliases(t)
    # (SELECT ... LIMIT 1) UNION ALL (SELECT ...): SQLite does not take parenthesised parts; make them sub-queries
    if _is_op(t, 0, "("):
        out, k = [], 0
        while k < len(t):
            if _is_op(t, k, "("):
                e = _close(t, k)
                if _word(t, _next(t, k)) in ("SELECT", "WITH"):
                    out.append(["raw", "SELECT * FROM "])
                out += t[k:e + 1]
                k = e + 1
            else:
                out.append(t[k])
                k += 1
        return out
    # DELETE p1 FROM Person p1, Person p2 WHERE ... -> DELETE FROM Person WHERE rowid IN (SELECT p1.rowid FROM ...)
    if _word(t, 0) == "DELETE":
        a = _next(t, 0)
        if a < len(t) and t[a][0] in ("word", "bq") and _word(t, a) != "FROM":
            alias = t[a][1]
            f = _next(t, a)
            if _is_op(t, f, "."):
                f = _next(t, _next(t, f))
            if _word(t, f) == "FROM":
                rest = t[f + 1:]
                table = alias
                for j, x in enumerate(rest):
                    if x[0] in ("word", "bq") and x[1] == alias:
                        p = _prev(rest, j)
                        if _word(rest, p) == "AS":
                            p = _prev(rest, p)
                        if p >= 0 and rest[p][0] in ("word", "bq") and _word(rest, p) not in _NOT_A_FUNCTION:
                            table = rest[p][1]
                            break
                return [["raw", f"DELETE FROM {table} WHERE rowid IN (SELECT {alias}.rowid FROM "]] + rest + [["op", ")"]]
    return t


def mysql_to_sqlite(sql: str) -> list[str]:
    """A MySQL script as SQLite statements. Raises SqlError for what cannot be translated."""
    t = []
    for kind, text in tokens(sql):
        if kind == "com":
            t.append(["ws", " "])
        elif kind == "str":
            t.append(["str", _string(text)])
        elif kind == "op" and text == "||":
            t.append(["word", "OR"])
        elif kind == "op" and text == "&&":
            t.append(["word", "AND"])
        elif kind == "op" and text == "<=>":
            t.append(["word", "IS"])
        elif kind == "word" and text.startswith("@"):
            raise _unsupported("A query with user variables (@x)")
        else:
            t.append([kind, text])
    t = _rewrite_structures(_rewrite_intervals(t))
    out = []
    for k, (kind, text) in enumerate(t):
        up = text.upper() if kind == "word" else ""
        before, after = _prev(t, k), _next(t, k)
        if up in ("ALL", "ANY", "SOME") and before >= 0 and t[before][0] == "op" and t[before][1] in _COMPARISONS \
                and _is_op(t, after, "("):
            raise _unsupported(f"A comparison with {up} (subquery)")
        if up in _RENAME and _is_op(t, after, "(") and not (up in ("LEFT", "RIGHT") and _word(t, before) == "NATURAL"):
            out.append(["word", _RENAME[up]])
        elif up in ("CURRENT_DATE", "CURDATE"):
            out.append(["raw", "m_curdate()"])
        elif kind == "op" and text == "/":
            out.append(["raw", "*1.0/"])                       # MySQL divides with decimals
        elif up == "DIV" and before >= 0:
            out.append(["raw", "/"])
        elif up == "MOD":
            out.append(["op", "%"])
        elif up == "RLIKE":
            out.append(["word", "REGEXP"])
        elif up == "BINARY" and _word(t, before) != "AS":
            out.append(["ws", " "])
        elif up == "DUAL" and _word(t, before) == "FROM":
            out[_prev(out, len(out))] = ["ws", " "]
        else:
            out.append([kind, text])
            if kind == "str" and "\\" in text and _word(t, before) == "LIKE":
                out.append(["raw", " ESCAPE '\\'"])
    statements, cur, depth = [], [], 0
    for tok in out + [["op", ";"]]:
        if tok[0] == "op" and tok[1] == "(":
            depth += 1
        elif tok[0] == "op" and tok[1] == ")":
            depth -= 1
        if tok[0] == "op" and tok[1] == ";" and depth == 0:
            if _strip(cur):
                statements.append(_join(_fix_statement(_strip(cur))))
            cur = []
        else:
            cur.append(tok)
    if _strip(cur):
        raise SqlError("Unbalanced parentheses in the query.", "syntax_error")
    return statements


# ───────────────────────── MySQL's functions, for SQLite ─────────────────────────
# Every function named m_* below is registered in SQLite under that name (see FUNCTIONS).

_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"]
_DATE_FORMATS = (("%Y-%m-%d %H:%M:%S.%f", True), ("%Y-%m-%d %H:%M:%S", True), ("%Y-%m-%d %H:%M", True),
                 ("%Y-%m-%dT%H:%M:%S", True), ("%Y-%m-%d", False), ("%Y/%m/%d", False), ("%Y%m%d", False))


def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _text(v) -> str:
    """A value as MySQL would write it inside a string."""
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() and abs(v) < 1e15 else repr(v)
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    return str(v)


def _datetime(x) -> tuple[dt.datetime | None, bool]:
    """A MySQL date / datetime value -> (datetime, had a time part), or (None, False)."""
    if x is None:
        return None, False
    s = str(int(x)) if _is_num(x) else str(x).strip()
    for fmt, has_time in _DATE_FORMATS:
        if _is_num(x) and fmt != "%Y%m%d":
            continue
        try:
            return dt.datetime.strptime(s, fmt), has_time
        except ValueError:
            continue
    return None, False


def _seconds(x) -> int | None:
    """'HH:MM:SS' (a TIME value) -> seconds."""
    m = re.match(r"^\s*(-?)(\d+):(\d{1,2})(?::(\d{1,2}))?", str(x)) if x is not None else None
    if not m:
        return None
    s = int(m.group(2)) * 3600 + int(m.group(3)) * 60 + int(m.group(4) or 0)
    return -s if m.group(1) else s


def _date_out(d: dt.datetime, with_time: bool) -> str:
    return d.strftime("%Y-%m-%d %H:%M:%S") if with_time else d.strftime("%Y-%m-%d")


def _add_months(d: dt.datetime, n: int) -> dt.datetime:
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year
    return d.replace(year=y, month=m + 1, day=min(d.day, calendar.monthrange(y, m + 1)[1]))


def m_date_add(x, n, unit):
    d, has_time = _datetime(x)
    try:
        n = int(round(float(n)))
    except (TypeError, ValueError):
        return None
    if d is None:
        return None
    unit = str(unit).upper()
    step = {"MICROSECOND": dt.timedelta(microseconds=1), "SECOND": dt.timedelta(seconds=1),
            "MINUTE": dt.timedelta(minutes=1), "HOUR": dt.timedelta(hours=1), "DAY": dt.timedelta(days=1),
            "WEEK": dt.timedelta(weeks=1)}
    if unit in step:
        return _date_out(d + step[unit] * n, has_time or unit in ("MICROSECOND", "SECOND", "MINUTE", "HOUR"))
    months = {"MONTH": 1, "QUARTER": 3, "YEAR": 12}.get(unit)
    return _date_out(_add_months(d, n * months), has_time) if months else None


def m_datediff(a, b):
    da, db = _datetime(a)[0], _datetime(b)[0]
    return None if da is None or db is None else (da.date() - db.date()).days


def m_to_days(x):
    d = _datetime(x)[0]
    return None if d is None else d.toordinal() + 365


def m_timestampdiff(unit, a, b):
    da, db = _datetime(a)[0], _datetime(b)[0]
    if da is None or db is None:
        return None
    unit = str(unit).upper()
    per = {"SECOND": 1, "MINUTE": 60, "HOUR": 3600, "DAY": 86400, "WEEK": 604800}.get(unit)
    if per:
        return int((db - da).total_seconds() / per)
    months = (db.year - da.year) * 12 + (db.month - da.month)
    if months > 0 and (db.day, db.time()) < (da.day, da.time()):
        months -= 1
    elif months < 0 and (db.day, db.time()) > (da.day, da.time()):
        months += 1
    return {"MONTH": months, "QUARTER": int(months / 3), "YEAR": int(months / 12)}.get(unit)


def m_timestampadd(unit, n, x):
    return m_date_add(x, n, unit)


def m_week(x, mode=0):
    d = _datetime(x)[0]
    if d is None:
        return None
    d, mode = d.date(), int(mode or 0)
    if mode == 3:
        return d.isocalendar()[1]
    jan1 = dt.date(d.year, 1, 1)
    if mode == 1:                                              # Monday first; week 1 is the first with 4+ days
        first = jan1 + dt.timedelta(days=(7 - jan1.weekday()) % 7)
        if (first - jan1).days >= 4:
            first -= dt.timedelta(days=7)
    else:                                                      # mode 0: Sunday first; days before it are week 0
        first = jan1 + dt.timedelta(days=(6 - jan1.weekday()) % 7)
    return 0 if d < first else (d - first).days // 7 + 1


def m_date_format(x, fmt):
    d = _datetime(x)[0]
    if d is None or fmt is None:
        return None
    hour12 = (d.hour % 12) or 12
    ampm = "AM" if d.hour < 12 else "PM"
    day = d.strftime("%Y-%m-%d")
    suffix = "th" if 11 <= d.day % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(d.day % 10, "th")
    rep = {"Y": f"{d.year:04d}", "y": f"{d.year % 100:02d}", "m": f"{d.month:02d}", "c": str(d.month),
           "d": f"{d.day:02d}", "e": str(d.day), "H": f"{d.hour:02d}", "k": str(d.hour), "h": f"{hour12:02d}",
           "I": f"{hour12:02d}", "l": str(hour12), "i": f"{d.minute:02d}", "s": f"{d.second:02d}",
           "S": f"{d.second:02d}", "f": f"{d.microsecond:06d}", "p": ampm, "M": _MONTHS[d.month - 1],
           "b": _MONTHS[d.month - 1][:3], "W": _DAYS[d.weekday()], "a": _DAYS[d.weekday()][:3],
           "j": f"{d.timetuple().tm_yday:03d}", "T": d.strftime("%H:%M:%S"), "r": d.strftime("%I:%M:%S ") + ampm,
           "w": str((d.weekday() + 1) % 7), "U": f"{m_week(day, 0):02d}", "u": f"{m_week(day, 1):02d}", "%": "%",
           "D": str(d.day) + suffix}
    return re.sub(r"%(.)", lambda m: rep.get(m.group(1), m.group(1)), str(fmt))


def m_str_to_date(s, fmt):
    if s is None or fmt is None:
        return None
    conv = {"Y": "%Y", "y": "%y", "m": "%m", "c": "%m", "d": "%d", "e": "%d", "H": "%H", "k": "%H", "h": "%I",
            "I": "%I", "i": "%M", "s": "%S", "S": "%S", "p": "%p", "M": "%B", "b": "%b", "W": "%A", "a": "%a",
            "T": "%H:%M:%S", "f": "%f", "%": "%%"}
    try:
        d = dt.datetime.strptime(str(s), re.sub(r"%(.)", lambda m: conv.get(m.group(1), m.group(1)), str(fmt)))
    except ValueError:
        return None
    return _date_out(d, bool(re.search(r"%[HkhIilsSTpf]", str(fmt))))


def _part(x, name: str):
    d = _datetime(x)[0]
    if d is None:
        s = _seconds(x)
        if s is not None and name in ("hour", "minute", "second"):
            return {"hour": s // 3600, "minute": s % 3600 // 60, "second": s % 60}[name]
        return None
    return {"year": d.year, "month": d.month, "day": d.day, "hour": d.hour, "minute": d.minute, "second": d.second,
            "dayofweek": d.isoweekday() % 7 + 1, "weekday": d.weekday(), "dayname": _DAYS[d.weekday()],
            "monthname": _MONTHS[d.month - 1], "quarter": (d.month - 1) // 3 + 1,
            "weekofyear": d.isocalendar()[1], "dayofyear": d.timetuple().tm_yday}[name]


def m_year(x): return _part(x, "year")
def m_month(x): return _part(x, "month")
def m_day(x): return _part(x, "day")
def m_hour(x): return _part(x, "hour")
def m_minute(x): return _part(x, "minute")
def m_second(x): return _part(x, "second")
def m_dayofweek(x): return _part(x, "dayofweek")
def m_weekday(x): return _part(x, "weekday")
def m_dayname(x): return _part(x, "dayname")
def m_monthname(x): return _part(x, "monthname")
def m_quarter(x): return _part(x, "quarter")
def m_weekofyear(x): return _part(x, "weekofyear")
def m_dayofyear(x): return _part(x, "dayofyear")


def m_extract(unit, x):
    unit = str(unit).upper()
    if unit == "WEEK":
        return m_week(x, 0)
    if unit in ("YEAR", "MONTH", "DAY", "HOUR", "MINUTE", "SECOND", "QUARTER"):
        return _part(x, unit.lower())
    if unit == "YEAR_MONTH":
        d = _datetime(x)[0]
        return None if d is None else d.year * 100 + d.month
    return None


def m_last_day(x):
    d = _datetime(x)[0]
    return None if d is None else d.replace(day=calendar.monthrange(d.year, d.month)[1]).strftime("%Y-%m-%d")


def m_now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def m_curdate():
    return time.strftime("%Y-%m-%d")


def m_date(x):
    d = _datetime(x)[0]
    return None if d is None else d.strftime("%Y-%m-%d")


def m_datetime(x):
    d = _datetime(x)[0]
    return None if d is None else d.strftime("%Y-%m-%d %H:%M:%S")


def m_sec_to_time(s):
    if s is None:
        return None
    s = int(float(s))
    sign, s = ("-" if s < 0 else ""), abs(s)
    return f"{sign}{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def m_time(x):
    return m_sec_to_time(_seconds(x))


def m_timediff(a, b):
    da, db = _datetime(a)[0], _datetime(b)[0]
    if da is not None and db is not None:
        return m_sec_to_time((da - db).total_seconds())
    sa, sb = _seconds(a), _seconds(b)
    return None if sa is None or sb is None else m_sec_to_time(sa - sb)


def m_time_to_sec(x):
    d = _datetime(x)[0]
    return _seconds(x) if d is None else d.hour * 3600 + d.minute * 60 + d.second


def m_unix_timestamp(x=None):
    if x is None:
        return int(time.time())
    d = _datetime(x)[0]
    return None if d is None else calendar.timegm(d.timetuple())


def m_from_unixtime(n):
    return None if n is None else dt.datetime.fromtimestamp(float(n), dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def m_concat(*a):
    return None if any(x is None for x in a) else "".join(_text(x) for x in a)


def m_concat_ws(sep, *a):
    return None if sep is None else _text(sep).join(_text(x) for x in a if x is not None)


def m_left(s, n):
    return None if s is None or n is None else _text(s)[:max(0, int(n))]


def m_right(s, n):
    if s is None or n is None:
        return None
    return _text(s)[-int(n):] if int(n) > 0 else ""


def m_substr(s, pos, length=None):
    if s is None or pos is None:
        return None
    s, pos = _text(s), int(pos)
    if pos == 0 or abs(pos) > len(s):
        return ""
    start = pos - 1 if pos > 0 else len(s) + pos
    if length is None:
        return s[start:]
    return s[start:start + int(length)] if int(length) > 0 else ""


def m_substring_index(s, delim, count):
    if s is None or delim is None or count is None:
        return None
    s, delim, count = _text(s), _text(delim), int(count)
    if not delim or count == 0:
        return ""
    parts = s.split(delim)
    return delim.join(parts[:count]) if count > 0 else delim.join(parts[count:])


def m_locate(sub, s, pos=1):
    if sub is None or s is None:
        return None
    return _text(s).lower().find(_text(sub).lower(), max(0, int(pos) - 1)) + 1


def _pad(s, n, pad, left: bool):
    if s is None or n is None or pad is None:
        return None
    s, n, pad = _text(s), int(n), _text(pad)
    if len(s) >= n:
        return s[:n]
    if not pad:
        return None
    fill = (pad * n)[:n - len(s)]
    return fill + s if left else s + fill


def m_lpad(s, n, pad): return _pad(s, n, pad, True)
def m_rpad(s, n, pad): return _pad(s, n, pad, False)


def m_repeat(s, n):
    return None if s is None or n is None else _text(s) * max(0, int(n))


def m_reverse(s):
    return None if s is None else _text(s)[::-1]


def m_space(n):
    return None if n is None else " " * max(0, int(n))


def m_char_length(s):
    return None if s is None else len(_text(s))


def m_length(s):
    return None if s is None else len(_text(s).encode("utf-8"))


def m_ascii(s):
    return None if s is None else (ord(_text(s)[0]) if _text(s) else 0)


def m_field(x, *items):
    if x is None:
        return 0
    return next((k + 1 for k, v in enumerate(items) if v is not None and _text(v).lower() == _text(x).lower()), 0)


def m_find_in_set(s, lst):
    if s is None or lst is None:
        return None
    parts = _text(lst).split(",") if _text(lst) else []
    return parts.index(_text(s)) + 1 if _text(s) in parts else 0


def _pick(values, pick):
    """GREATEST / LEAST: numbers compare as numbers (also numeric strings), anything else as text."""
    if any(x is None for x in values):
        return None
    if all(_is_num(x) for x in values):
        return pick(values)
    if all(re.match(r"^-?\d+(\.\d+)?$", _text(x)) for x in values):
        return pick([float(x) for x in values])
    return pick([_text(x) for x in values])


def m_greatest(*a): return _pick(a, max)
def m_least(*a): return _pick(a, min)


def m_if(cond, a, b):
    if _is_num(cond):
        return a if cond != 0 else b
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)", str(cond)) if cond is not None else None
    return a if m and float(m.group(1)) != 0 else b


def m_isnull(x):
    return 1 if x is None else 0


def m_floor(x):
    return None if x is None else math.floor(float(x))


def m_ceil(x):
    return None if x is None else math.ceil(float(x))


def m_pow(a, b):
    return None if a is None or b is None else float(a) ** float(b)


def m_sqrt(x):
    return None if x is None or float(x) < 0 else math.sqrt(float(x))


def m_log(a, b=None):
    try:
        if b is None:
            return math.log(float(a)) if float(a) > 0 else None
        return math.log(float(b), float(a)) if float(a) > 0 and float(a) != 1 and float(b) > 0 else None
    except (TypeError, ValueError):
        return None


def m_log2(x): return m_log(2, x)
def m_log10(x): return m_log(10, x)
def m_ln(x): return m_log(x)


def m_exp(x):
    return None if x is None else math.exp(float(x))


def m_sign(x):
    return None if x is None else (float(x) > 0) - (float(x) < 0)


def m_mod(a, b):
    if a is None or b is None or float(b) == 0:
        return None
    if isinstance(a, int) and isinstance(b, int):
        return a - b * int(a / b)
    return math.fmod(float(a), float(b))


def _quantize(x, d: int, rounding) -> Decimal:
    v = Decimal(str(x))
    if d >= 0:
        return v.quantize(Decimal(1).scaleb(-d), rounding=rounding)
    return v.scaleb(d).quantize(Decimal(1), rounding=rounding).scaleb(-d)


def m_round(x, d=0):
    """MySQL ROUND: halves away from zero (exact decimals), whole numbers stay whole."""
    if x is None or d is None:
        return None
    try:
        v = _quantize(x, int(d), ROUND_HALF_UP)
    except InvalidOperation:
        return None
    return int(v) if isinstance(x, int) or int(d) <= 0 else float(v)


def m_truncate(x, d):
    if x is None or d is None:
        return None
    try:
        v = _quantize(x, int(d), ROUND_DOWN)
    except InvalidOperation:
        return None
    return int(v) if int(d) <= 0 else float(v)


def m_pi():
    return math.pi


def m_rand(seed=None):
    return random.random() if seed is None else random.Random(seed).random()


def m_format(x, d=0):
    return None if x is None else f"{float(x):,.{max(0, int(d or 0))}f}"


def m_tuple(*a):
    """COUNT(DISTINCT a, b) counts distinct (a, b) pairs with no NULL in them."""
    return None if any(x is None for x in a) else json.dumps(a, default=str)


_POSIX = {"alpha": "a-zA-Z", "digit": "0-9", "alnum": "a-zA-Z0-9", "upper": "A-Z", "lower": "a-z", "space": r"\s",
          "punct": r"!-/:-@\[-`{-~", "xdigit": "0-9A-Fa-f", "blank": r" \t", "word": r"\w"}


def _pattern(p) -> str:
    p = _text(p).replace("[[:<:]]", r"\b").replace("[[:>:]]", r"\b")
    return re.sub(r"\[:(\w+):\]", lambda m: _POSIX.get(m.group(1), m.group(0)), p)


def _search(p, s, flags=re.I):
    try:
        return re.search(_pattern(p), _text(s), flags)
    except re.error as e:
        raise ValueError(f"Invalid regular expression: {e}") from e


def m_regexp(pattern, value):
    """x REGEXP p: MySQL matches case-insensitively (the default collation)."""
    if pattern is None or value is None:
        return None
    return 1 if _search(pattern, value) else 0


def m_regexp_like(s, p, flags=""):
    if s is None or p is None:
        return None
    return 1 if _search(p, s, 0 if "c" in (flags or "") else re.I) else 0


def m_regexp_replace(s, p, r):
    if s is None or p is None or r is None:
        return None
    return re.sub(_pattern(p), re.sub(r"\$(\d)", r"\\\1", _text(r)), _text(s))


def m_regexp_substr(s, p):
    if s is None or p is None:
        return None
    m = _search(p, s)
    return m.group(0) if m else None


def m_regexp_instr(s, p):
    if s is None or p is None:
        return None
    m = _search(p, s)
    return m.start() + 1 if m else 0


def _sort_key(v):
    if v is None:
        return (0, 0, "")
    return (1, v, "") if _is_num(v) else (2, 0, _text(v).lower())


class _GroupConcat:
    """The aggregate m_group_concat(x, separator, distinct, k1, desc1, k2, desc2, ...)."""

    def __init__(self):
        self.rows, self.sep, self.distinct = [], ",", False

    def step(self, value, sep=",", distinct=0, *keys):
        self.sep, self.distinct = ("," if sep is None else _text(sep)), bool(distinct)
        if value is not None:
            self.rows.append((keys, value))

    def finalize(self):
        if not self.rows:
            return None
        rows = self.rows
        for p in reversed(range(len(rows[0][0]) // 2)):
            rows = sorted(rows, key=lambda r: _sort_key(r[0][2 * p]), reverse=bool(rows[0][0][2 * p + 1]))
        out, seen = [], set()
        for _, v in rows:
            s = _text(v)
            if self.distinct and s.lower() in seen:
                continue
            seen.add(s.lower())
            out.append(s)
        return self.sep.join(out)


FUNCTIONS = {name: fn for name, fn in globals().items() if name.startswith("m_") and callable(fn)}


# ───────────────────────── running ─────────────────────────

def _database(data: dict, deadline: float) -> sqlite3.Connection:
    """An in-memory database holding the example's tables, with MySQL's functions and a time limit."""
    db = sqlite3.connect(":memory:")
    for name, fn in FUNCTIONS.items():
        db.create_function(name, -1, fn)
    db.create_function("regexp", 2, m_regexp)
    db.create_aggregate("m_group_concat", -1, _GroupConcat)
    headers, rows = data.get("headers") or {}, data.get("rows") or {}
    for table, cols in headers.items():
        values = rows.get(table) or []
        decl = []
        for c, col in enumerate(cols):
            present = [r[c] for r in values if c < len(r) and r[c] is not None]
            numeric = present and all(_is_num(v) for v in present)
            decl.append(f'"{col}"' + (" NUMERIC" if numeric else " TEXT COLLATE NOCASE" if present else ""))
        db.execute(f'CREATE TABLE "{table}" ({", ".join(decl)})')
        db.executemany(f'INSERT INTO "{table}" VALUES ({", ".join("?" * len(cols))})',
                       [(list(r) + [None] * len(cols))[:len(cols)] for r in values])
    db.set_authorizer(lambda action, *_: sqlite3.SQLITE_DENY if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH)
                      else sqlite3.SQLITE_OK)
    db.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 20_000)
    return db


def _table(cur: sqlite3.Cursor) -> dict:
    rows = cur.fetchmany(MAX_ROWS + 1)
    if len(rows) > MAX_ROWS:
        raise SqlError(f"The query returned more than {MAX_ROWS:,} rows.")
    return {"headers": [_header(d[0]) for d in cur.description], "values": [[_value(v) for v in r] for r in rows]}


def _header(h: str) -> str:
    """A column name SQLite took from the rewritten expression, back in the MySQL spelling that was written."""
    h = re.sub(r"\bm_(\w+)", lambda m: _MYSQL_NAME.get(m.group(0), m.group(1).upper()), h)
    return h.replace("*1.0/", "/")


def _value(v):
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    if isinstance(v, float) and not math.isfinite(v):
        return str(v)
    return v


def _run_function(db: sqlite3.Connection, sql: str, data: dict) -> dict:
    """CREATE FUNCTION f(N INT) RETURNS INT BEGIN [DECLARE ...;] [SET ...;] RETURN (...); END, called with the
    example's argument (nth-highest-salary)."""
    m = re.search(r"CREATE\s+FUNCTION\s+(\w+)\s*\(([^)]*)\)\s*RETURNS\s+\w+(?:\(\d+\))?\s*(?:DETERMINISTIC\s*)?BEGIN(.*)END",
                  sql, re.I | re.S)
    if not m:
        raise _unsupported("This CREATE FUNCTION")
    fname, params, body = m.group(1), m.group(2), m.group(3)
    names = [p.split()[0] for p in params.split(",") if p.strip()]
    arg = data.get("argument")
    if isinstance(arg, dict):
        arg = next(iter(arg.values()), None)
    if isinstance(arg, list):
        arg = arg[0] if arg else None
    env = {names[0]: arg} if names else {}

    def scalar(expr: str):
        for k, v in env.items():
            expr = re.sub(rf"(?<![\w@]){re.escape(k)}(?!\w)", "NULL" if v is None else repr(v), expr)
        while expr.startswith("(") and expr.endswith(")") and _close(tokens(expr), 0) == len(tokens(expr)) - 1:
            expr = expr[1:-1].strip()                          # RETURN ( SELECT ... ): the query inside
        text = mysql_to_sqlite(expr)[0]
        row = db.execute(text if re.match(r"(?i)\s*(SELECT|WITH)\b", text) else "SELECT " + text).fetchone()
        return row[0] if row else None

    result = None
    for stmt in (s.strip() for s in re.split(r";\s*(?![^()]*\))", body)):
        head = stmt.upper()
        if head.startswith("DECLARE"):
            d = re.match(r"DECLARE\s+(\w+)\s+\w+(?:\(\d+(?:,\d+)?\))?(?:\s+DEFAULT\s+(.*))?$", stmt, re.I | re.S)
            if d:
                env[d.group(1)] = scalar(d.group(2)) if d.group(2) else None
        elif head.startswith("SET"):
            name, _, expr = stmt[3:].partition("=")
            env[name.strip()] = scalar(expr.strip())
        elif head.startswith("RETURN"):
            result = scalar(stmt[6:].strip())
            break
    return {"headers": [f"{fname}({arg})"], "values": [[_value(result)]]}


def _execute(query: str, data: dict, deadline: float) -> dict:
    db = _database(data, deadline)
    try:
        plain = "".join(" " if kind == "com" else text for kind, text in tokens(query)).strip()
        if re.match(r"CREATE\s+FUNCTION\b", plain, re.I):
            return _run_function(db, plain, data)
        statements = mysql_to_sqlite(query)
        if not statements:
            raise SqlError("The query is empty.", "syntax_error")
        table, target = None, None
        for text in statements:
            cur = db.execute(text)
            if cur.description:
                table = _table(cur)
            elif re.match(r"\s*(UPDATE|DELETE|INSERT)\b", text, re.I):
                m = re.search(r"(?i)\b(?:UPDATE|FROM|INTO)\s+[`\"]?(\w+)", text)
                target = m.group(1) if m else None
        if table is None and target:                           # UPDATE / DELETE problems: the table afterwards
            table = _table(db.execute(f'SELECT * FROM "{target}"'))
        if table is None:
            raise SqlError("The query did not return a table.")
        return table
    finally:
        db.close()


def error_symptom(message: str) -> str:
    """The tag for a database message, SQLite's or MySQL's: syntax_error, time_limit or runtime_error."""
    m = message.lower()
    if "interrupted" in m or "time limit" in m:
        return "time_limit"
    if "syntax" in m or "incomplete input" in m or "unrecognized token" in m or "unbalanced parentheses" in m:
        return "syntax_error"
    return "runtime_error"


def run(query: str, data: dict | str, timeout: float = TIME_LIMIT) -> dict:
    """Run a MySQL query on one example's tables ({"headers": {table: [cols]}, "rows": {table: [[...]]}}).
    Returns {"headers": [...], "values": [[...]]}, or {"error": message, "symptom": tag} when it cannot run
    (tag: syntax_error | runtime_error | time_limit | unsupported). Stops after `timeout` seconds."""
    if isinstance(data, str):
        data = json.loads(data)
    try:
        return _execute(query, data, time.monotonic() + timeout)
    except SqlError as e:
        return {"error": str(e), "symptom": e.symptom}
    except sqlite3.Error as e:
        symptom = error_symptom(str(e))
        if symptom == "time_limit":
            return {"error": f"Time limit: the query was still running after {timeout:g} s.", "symptom": symptom}
        return {"error": f"{e} (the local runner uses SQLite; if this is valid MySQL, run it on LeetCode)",
                "symptom": symptom}
    except (IndexError, ValueError, TypeError) as e:           # the translator met a shape it does not know
        return {"error": str(_unsupported(f"This query ({type(e).__name__} while translating it)")),
                "symptom": "unsupported"}


# ───────────────────────── expected output, from the statement ─────────────────────────

def parse_table(text: str) -> dict | None:
    """The table drawn with | under an example's Output, as {"headers": [...], "values": [[...]]}; None if none."""
    rows = [line.strip() for line in text.split("\n") if line.strip().startswith("|")]
    if not rows:
        return None
    cells = [[c.strip() for c in r.strip("|").split("|")] for r in rows]
    return {"headers": cells[0], "values": [[None if v.lower() == "null" else v for v in r] for r in cells[1:]]}


def is_ordered(content: str) -> bool:
    """Does the statement fix the row order (it asks for an order and does not say "any order")?"""
    text = re.sub(r"<[^>]+>", " ", content or "")
    asks = re.search(r"\b(?:order(?:ed)?\s+by|sorted\s+by|in\s+(?:ascending|descending)\s+order)", text, re.I)
    return bool(asks) and not re.search(r"\bany\s+order\b", text, re.I)


# ───────────────────────── comparing ─────────────────────────

def _cell(v):
    """A cell for comparison: None, a float for anything numeric, else the text."""
    if v is None:
        return None
    if isinstance(v, (bool, int, float)):
        return float(v)
    s = str(v).strip()
    if s.lower() == "null":
        return None
    return float(s) if re.match(r"^-?\d+(\.\d+)?(e-?\d+)?$", s, re.I) else s


def _cells(table: dict) -> list[list]:
    return [[_cell(x) for x in r] for r in table.get("values") or []]


def _headers(table: dict) -> list[str]:
    return [re.sub(r"\s+|`", "", str(h)).lower() for h in table.get("headers") or []]


def _row_key(row: list) -> tuple:
    """Sorts and groups rows; numbers within the comparison tolerance share a key."""
    return tuple((0, 0.0, "") if x is None else (1, round(x, 4), "") if isinstance(x, float) else (2, 0.0, x.lower())
                 for x in row)


def _cell_equal(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):          # MySQL divides to 4 decimals: 0.3333
        return abs(a - b) <= 5.1e-5 + 1e-9 * abs(b)
    return a == b


def results_match(got: dict, expected: dict, ordered: bool = False) -> bool:
    """LeetCode's comparison: same header (case and spaces aside), same rows; in any order unless `ordered`."""
    if _headers(got) != _headers(expected):
        return False
    g, e = _cells(got), _cells(expected)
    if len(g) != len(e):
        return False
    if not ordered:
        g, e = sorted(g, key=_row_key), sorted(e, key=_row_key)
    return all(len(r1) == len(r2) and all(_cell_equal(a, b) for a, b in zip(r1, r2)) for r1, r2 in zip(g, e))


# ───────────────────────── symptoms ─────────────────────────

def _pair_rows(got: list[list], expected: list[list]) -> list[tuple[list, list]] | None:
    """Pair each wrong row with the expected row it was meant to be: the one with the same key (its first column)
    that shares the most cells; a lone number has no key and pairs in sorted order. None when some row has no
    counterpart, which makes the difference one of rows, not of values."""
    if not got or len(got) != len(expected):
        return None
    pairs, left = [], list(expected)
    one_number = all(len(r) == 1 and not isinstance(r[0], str) for r in got + expected)
    for g in sorted(got, key=_row_key):
        if one_number:
            best = min(left, key=_row_key)
        else:
            same_key = [e for e in left if _cell_equal(g[0], e[0])]
            if not same_key:
                return None
            best = max(same_key, key=lambda e: sum(_cell_equal(a, b) for a, b in zip(g, e)))
        left.remove(best)
        pairs.append((g, best))
    return pairs


def _value_symptom(pairs: list[tuple[list, list]]) -> str:
    """Why paired rows differ: null_vs_value, rounding, inflated_aggregate or wrong_values."""
    diffs = [(a, b) for g, e in pairs for a, b in zip(g, e) if not _cell_equal(a, b)]
    if not diffs:                                              # apart only at the edge of the tolerance
        return "rounding"
    if all((a is None) != (b is None) for a, b in diffs):
        return "null_vs_value"
    if not all(isinstance(a, float) and isinstance(b, float) for a, b in diffs):
        return "wrong_values"
    if all(abs(a - b) <= 0.51 or math.trunc(a) == b or math.trunc(b) == a for a, b in diffs):
        return "rounding"
    multiplied = any(b != 0 and a / b >= 2 and (a / b).is_integer() for a, b in diffs)
    return "inflated_aggregate" if multiplied or diffs[0][0] > diffs[0][1] else "wrong_values"


def symptoms(got: dict, expected: dict, ordered: bool = False) -> list[str]:
    """The failure tags (CONTRACT section 6) for a result that does not match, derived from the two tables alone."""
    tags = []
    if _headers(got) != _headers(expected):
        tags.append("wrong_columns")
    g, e = _cells(got), _cells(expected)
    if not g and e:
        return tags + ["empty_result"]
    if len(got.get("headers") or []) != len(expected.get("headers") or []):
        return tags
    have, want = Counter(map(_row_key, g)), Counter(map(_row_key, e))
    if have == want:
        if ordered and [_row_key(r) for r in g] != [_row_key(r) for r in e]:
            tags.append("wrong_order")
        return tags or ["wrong_values"]
    repeated = any(n > want[k] >= 1 for k, n in have.items())
    extra = [r for r in g if _row_key(r) not in want]
    missing = [r for r in e if _row_key(r) not in have]
    pairs = _pair_rows(extra, missing) if len(g) == len(e) and not repeated else None
    if pairs:
        return tags + [_value_symptom(pairs)]
    if any(have[k] < n for k, n in want.items()):
        tags.append("missing_rows")
    if extra:
        tags.append("extra_rows")
    if repeated:
        tags.append("duplicate_rows")
    return tags
