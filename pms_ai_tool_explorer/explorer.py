"""Helpers of the explorer tools that need no database.

* ``check_select`` accepts one read statement and nothing else. It is a
  second line of defence: the database role of the explorer can only read,
  and only in read-only transactions.
* ``sql_fingerprint`` and ``fingerprint`` group the calls that only differ in
  their literals, to find what people ask again and again.
* ``redact_lines`` hides secrets written in source code.
* ``to_json_value`` turns database values into JSON values of bounded size.
"""

import datetime
import decimal
import hashlib
import json
import math
import re
import uuid

READ_KEYWORDS = ("select", "with", "values", "table")
# Functions that reach files, other servers or the server settings, or that
# run SQL given as text (it would escape the plan and the log).
FORBIDDEN_FUNCTIONS = re.compile(
    r"\b("
    r"dblink\w*|postgres_fdw\w*|pg_read_\w+|pg_ls_\w+|pg_stat_file|lo_\w+"
    r"|set_config|pg_sleep\w*|pg_terminate_backend|pg_cancel_backend"
    r"|pg_reload_conf|pg_rotate_logfile"
    r"|(?:query|cursor|table|schema|database)_to_(?:xml|json|xmlschema)\w*"
    r")\s*\(",
    re.IGNORECASE,
)
_IDENT_CHAR = re.compile(r"[A-Za-z0-9_$]")
_DOLLAR_TAG = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$")
_NUMBER = re.compile(r"(?<![A-Za-z0-9_$.])\d+(?:\.\d+)?(?:e[+-]?\d+)?\b", re.IGNORECASE)
_VALUE_LIST = re.compile(r"\(\s*\?(?:\s*,\s*\?)*\s*\)")
_SPACES = re.compile(r"\s+")
_PUNCTUATION_SPACES = re.compile(r"\s*([=<>!,()+*/|:%-])\s*")


class SqlCheckError(ValueError):
    """The query is not one statement that only reads.

    ``code`` names the problem, so the caller can explain it in the language
    of the user; ``detail`` is the function refused, if any.
    """

    def __init__(self, code, detail=None):
        super().__init__(code, detail)
        self.code = code
        self.detail = detail


def _end_of_block_comment(query, index):
    depth, end = 1, index + 2
    while end < len(query) and depth:
        if query.startswith("/*", end):
            depth, end = depth + 1, end + 2
        elif query.startswith("*/", end):
            depth, end = depth - 1, end + 2
        else:
            end += 1
    if depth:
        raise SqlCheckError("unclosed_comment")
    return end


def _end_of_quoted(query, index, quote, escapes=False):
    """End of a text or a name in quotes, where a doubled quote is escaped."""
    end = index + 1
    while True:
        if end >= len(query):
            raise SqlCheckError("unclosed_text" if quote == "'" else "unclosed_name")
        if escapes and query[end] == "\\":
            end += 2
        elif query[end] == quote:
            if query[end + 1 : end + 2] != quote:
                return end + 1
            end += 2
        else:
            end += 1


def _end_of_dollar_quoted(query, match):
    tag = match.group(0)
    close = query.find(tag, match.end())
    if close < 0:
        raise SqlCheckError("unclosed_text")
    return close + len(tag)


def _next_chunk(query, index):
    """Kind and end of the chunk that starts at ``index``, or None for code."""
    char = query[index]
    pair = query[index : index + 2]
    if pair == "--":
        end = query.find("\n", index)
        return "comment", len(query) if end < 0 else end
    if pair == "/*":
        return "comment", _end_of_block_comment(query, index)
    if char == "'":
        # E'...' strings accept backslash escapes.
        escapes = (
            index > 0
            and query[index - 1] in "eE"
            and (index < 2 or not _IDENT_CHAR.match(query[index - 2]))
        )
        return "string", _end_of_quoted(query, index, "'", escapes)
    if char == '"':
        return "ident", _end_of_quoted(query, index, '"')
    if char == "$" and not (index > 0 and _IDENT_CHAR.match(query[index - 1])):
        match = _DOLLAR_TAG.match(query, index)
        if match:
            return "string", _end_of_dollar_quoted(query, match)
    if char == ";":
        return "semicolon", index + 1
    return None


def _scan(query):
    """Split a query into chunks: code, string, ident, comment and semicolon."""
    chunks = []
    index = start = 0
    while index < len(query):
        found = _next_chunk(query, index)
        if not found:
            index += 1
            continue
        kind, end = found
        if index > start:
            chunks.append(("code", query[start:index]))
        chunks.append((kind, query[index:end]))
        index = start = end
    if len(query) > start:
        chunks.append(("code", query[start:]))
    return chunks


def check_select(query):
    """Return the only statement of ``query``, without comments.

    Raises ``SqlCheckError`` if the query has no statement or several, if it
    does not start as a read (SELECT, WITH, VALUES or TABLE), or if it calls a
    function the explorer refuses.
    """
    statements = [[]]
    for kind, text in _scan(query):
        if kind == "semicolon":
            statements.append([])
        else:
            statements[-1].append((kind, text))
    real = [
        chunks
        for chunks in statements
        if any(kind != "comment" and text.strip() for kind, text in chunks)
    ]
    if not real:
        raise SqlCheckError("empty")
    if len(real) > 1:
        raise SqlCheckError("several")
    chunks = real[0]
    # Comments become spaces: a trailing "--" would swallow what the explorer
    # adds around the statement.
    statement = "".join(" " if kind == "comment" else text for kind, text in chunks)
    statement = statement.strip()
    code = " ".join(
        text if kind == "code" else text.strip('"') if kind == "ident" else " "
        for kind, text in chunks
    )
    words = code.replace("(", " ").split()
    if not words or words[0].lower() not in READ_KEYWORDS:
        raise SqlCheckError("not_read")
    forbidden = FORBIDDEN_FUNCTIONS.search(code)
    if forbidden:
        raise SqlCheckError("function", forbidden.group(1))
    return statement


def _digest(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def sql_fingerprint(statement):
    """Fingerprint of a statement and its normalised text.

    Literals become ``?`` and lists of them ``(?)``, so the same query asked
    for another hotel or another month gets the same fingerprint.
    """
    parts = []
    for kind, text in _scan(statement):
        if kind == "string":
            parts.append(" ? ")
        elif kind == "ident":
            parts.append(text.lower())
        elif kind == "code":
            parts.append(_NUMBER.sub("?", text.lower()))
    normalized = _SPACES.sub(" ", " ".join(parts)).strip()
    normalized = _PUNCTUATION_SPACES.sub(r"\1", normalized)
    normalized = _VALUE_LIST.sub("(?)", normalized)
    return _digest(normalized), normalized


def fingerprint(*parts):
    """Fingerprint of the operation of a non-SQL call (its kind and target)."""
    return _digest(
        "|".join(_SPACES.sub(" ", str(part or "")).strip().lower() for part in parts)
    )


# Secrets written in code. Values are replaced; names are kept.
_PEM_BEGIN = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_PEM_END = re.compile(r"-----END [A-Z ]*PRIVATE KEY-----")
_TOKENS = [
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AKIA***"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36}\b"), "gh_***"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"), "xox-***"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"), "AIza***"),
    (re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{16,}"), "sk_live_***"),
    (
        re.compile(
            r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
        ),
        "eyJ***",
    ),
    (
        re.compile(r"\b([a-z][a-z0-9+.-]*://[^/\s:@'\"]+:)[^/\s:@'\"]{4,}@"),
        r"\1***@",
    ),
]
_ASSIGNED = re.compile(
    r"(?i)\b([a-z0-9_]*(?:password|passwd|secret|token|api_?key|apikey|private_?key)"
    r"[a-z0-9_]*\s*[:=]\s*[rbuf]?)(['\"])([^'\"\s]{12,})\2"
)
_IDENTIFIER_LIKE = re.compile(r"^[A-Za-z0-9_]+(?:[.\-/][A-Za-z0-9_]+)*$")


def _secret_like(value):
    """Whether a literal assigned to a password, token... looks like a secret.

    Parameter names (``module.api_token``), field names and URLs are not.
    """
    if _IDENTIFIER_LIKE.match(value) and not re.search(r"\d", value):
        return False
    if "://" in value and "@" not in value:
        return False
    return bool(re.search(r"\d", value) and re.search(r"[A-Za-z]", value))


def _redact_assigned(match):
    if not _secret_like(match.group(3)):
        return match.group(0)
    return f"{match.group(1)}{match.group(2)}***{match.group(2)}"


def redact_lines(lines):
    """Hide the secrets of some lines of code, keeping one output per input."""
    output = []
    in_key = False
    for line in lines:
        if in_key:
            if _PEM_END.search(line):
                in_key = False
                output.append(line)
            else:
                output.append("***")
            continue
        if _PEM_BEGIN.search(line):
            in_key = not _PEM_END.search(line)
            output.append(_PEM_BEGIN.search(line).group(0) + (" ***" if in_key else ""))
            continue
        for pattern, replacement in _TOKENS:
            line = pattern.sub(replacement, line)
        output.append(_ASSIGNED.sub(_redact_assigned, line))
    return output


def truncate_text(text, limit):
    return text if len(text) <= limit else text[: max(limit - 1, 0)] + "…"


def to_json_value(value, max_chars):  # noqa: C901
    """A value read from the database, as JSON of bounded size."""
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, decimal.Decimal):
        if not value.is_finite():
            return str(value)
        return float(value) if abs(value) < 10**15 else str(value)
    if isinstance(value, datetime.datetime | datetime.date | datetime.time):
        return value.isoformat()
    if isinstance(value, datetime.timedelta):
        return str(value)
    if isinstance(value, bytes | bytearray | memoryview):
        return f"<binary, {len(value)} bytes>"
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict | list):
        text = json.dumps(value, ensure_ascii=False, default=str)
        return value if len(text) <= max_chars else truncate_text(text, max_chars)
    return truncate_text(str(value), max_chars)


def to_csv_value(value):
    """A value read from the database, as text for a CSV cell."""
    if value is None:
        return ""
    if isinstance(value, dict | list):
        return json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, bytes | bytearray | memoryview):
        return f"<binary, {len(value)} bytes>"
    if isinstance(value, datetime.datetime | datetime.date | datetime.time):
        return value.isoformat()
    return str(value)


def plan_summary(plan):
    """Total cost and relations of a plan given by ``EXPLAIN (FORMAT JSON)``."""
    if isinstance(plan, str):
        plan = json.loads(plan)
    root = plan[0]["Plan"]
    relations = set()
    stack = [root]
    while stack:
        node = stack.pop()
        if node.get("Relation Name"):
            relations.add(node["Relation Name"])
        stack.extend(node.get("Plans", []))
    return float(root.get("Total Cost", 0.0)), relations
