from __future__ import annotations

import re

from .errors import ExecutionError

_FLAG_CHARS: dict[str, int] = {
    "i": re.IGNORECASE,
    "m": re.MULTILINE,
    "s": re.DOTALL,
}

# Inline group flags accepted in (?flags) / (?flags:...) headers.
_GROUP_FLAGS = frozenset("aiLmsux")
# A well-formed bounded quantifier: {m}, {m,}, {m,n}.
_BRACES = re.compile(r"\{(\d+)(,\d*)?\}")


def parse_regex_flags(flags: str | None) -> int:
    if not flags:
        return 0
    unknown = sorted(set(flags) - _FLAG_CHARS.keys())
    if unknown:
        raise ExecutionError(f"Unknown regex flag(s): {''.join(unknown)} (supported: i, m, s)")
    seen: set[str] = set()
    duplicates: set[str] = set()
    for char in flags:
        if char in seen:
            duplicates.add(char)
        seen.add(char)
    if duplicates:
        raise ExecutionError(f"Duplicate regex flag(s): {''.join(sorted(duplicates))}")
    result = 0
    for char in flags:
        if char in _FLAG_CHARS:
            result |= _FLAG_CHARS[char]
    return result


def compile_safe_regex(pattern: str, flags: int = 0, *, label: str) -> re.Pattern[str]:
    try:
        compiled = re.compile(pattern, flags)
    except re.error as exc:
        raise ExecutionError(f"invalid {label} {pattern!r}: {exc}") from exc
    if _contains_nested_repeat(pattern):
        raise ExecutionError(
            f"unsafe {label} {pattern!r}: nested repeated subpatterns are not allowed"
        )
    return compiled


def _contains_nested_repeat(pattern: str) -> bool:
    """Heuristic detector for the classic catastrophic-backtracking shape where
    a quantifier is applied to a subexpression that itself contains a quantifier
    (e.g. ``(a+)+``).

    This scans the pattern string rather than walking CPython's private ``re``
    AST. The previous implementation unpacked the internal tuple shapes of
    ``re._parser`` / ``re._constants`` (e.g. ``_, _, repeated_tokens = arg``),
    which are undocumented and have changed between Python releases; a string
    scan has no such version coupling.

    It is a conservative *safe-subset* check, not a complete ReDoS analyser.

    - It catches the common ``(a+)+`` family, including doubly-nested groups
      such as ``((a+))+``.
    - It may still let through other backtracking bombs that do not use the
      nested-quantifier shape (e.g. ambiguous alternation like ``(a|a)+``).
      Treat third-party-supplied adapters as untrusted input regardless.
    - Verbose mode (``(?x)`` / ``(?x:...)``) is honoured: whitespace and
      ``# ...`` comments are skipped so a ``+`` inside a comment is not mistaken
      for a quantifier.
    """
    n = len(pattern)
    # Verbose mode can be turned on globally or scoped to a (?x:...) group, and
    # a later (?-x) can turn it back off. Track one bit per active scope.
    verbose_stack: list[bool] = [False]
    # For each open group: [contains_quant, sealed].
    #   contains_quant — whether the body has contained a quantifier so far.
    #   sealed — True for atomic groups ``(?>...)``, whose body cannot be
    #            backtracked into from outside. A sealed group does not propagate
    #            its inner quantifier upward, so ``(?>a+)+`` is not a nested
    #            repeat.
    group_stack: list[list[bool]] = []
    # Whether the atom ending at the cursor already carries a (greedy/lazy)
    # quantifier.
    atom_quantified = False
    # Whether the atom ending at the cursor *contains* a quantifier in its body
    # (e.g. a group that enclosed ``a+``). Quantifying such an atom is a nested
    # repeat.
    atom_contains_quant = False
    i = 0
    while i < n:
        c = pattern[i]
        if c == "\\":
            # Escaped char: a single atom with no inner quantifier.
            i += 2
            atom_quantified = False
            atom_contains_quant = False
            continue
        if verbose_stack[-1] and c in " \t\n\r\f\v":
            i += 1
            continue
        if verbose_stack[-1] and c == "#":
            # Comment runs to end of line.
            nl = pattern.find("\n", i)
            i = n if nl == -1 else nl + 1
            continue
        if c == "[":
            i = _skip_charclass(pattern, i)
            atom_quantified = False
            atom_contains_quant = False
            continue
        if c == "(":
            j, is_flag_group, verbose_after, atomic = _skip_group_header(
                pattern, i, verbose_stack[-1]
            )
            if is_flag_group:
                # (?flags) / (?P=NAME): no body, not a repeatable atom. A flag
                # group like ``(?x)`` toggles verbose for the *current* scope
                # (rather than opening a child scope).
                i = j
                verbose_stack[-1] = verbose_after
                atom_quantified = False
                atom_contains_quant = False
                continue
            group_stack.append([False, atomic])
            verbose_stack.append(verbose_after)
            i = j
            atom_quantified = False
            atom_contains_quant = False
            continue
        if c == ")":
            inner_has_quant, sealed = group_stack.pop() if group_stack else (False, False)
            if len(verbose_stack) > 1:
                verbose_stack.pop()
            atom_quantified = False
            # A sealed (atomic) group cannot be backtracked into from outside,
            # so it does not expose its inner quantifier to the enclosing
            # context: ``(?>a+)+`` is safe.
            atom_contains_quant = inner_has_quant and not sealed
            # Propagate to the new top of stack only when not sealed.
            if inner_has_quant and not sealed and group_stack:
                group_stack[-1][0] = True
            i += 1
            continue
        if c in "+*?":
            i += 1
            if i < n and pattern[i] == "?":  # lazy
                i += 1
            possessive = i < n and pattern[i] == "+"
            if possessive:
                i += 1
            if possessive:
                # Possessive quantifier disables backtracking for this atom, so
                # it neither constitutes a nested repeat nor propagates upward.
                atom_quantified = False
                atom_contains_quant = False
                continue
            if atom_quantified:
                # Should not happen: only reachable for the redundant ``??`` /
                # ``*?`` lazy-after-quantifier shapes, which Python rejects
                # during compile. Treat conservatively as a literal.
                atom_quantified = False
                atom_contains_quant = False
                continue
            if atom_contains_quant:
                return True
            atom_quantified = True
            if group_stack:
                group_stack[-1][0] = True
            continue
        if c == "{":
            m = _BRACES.match(pattern, i)
            if not m:
                i += 1
                atom_quantified = False
                atom_contains_quant = False
                continue
            i = m.end()
            if i < n and pattern[i] == "?":  # lazy
                i += 1
            possessive = i < n and pattern[i] == "+"
            if possessive:
                i += 1
            if possessive:
                atom_quantified = False
                atom_contains_quant = False
                continue
            if atom_quantified or atom_contains_quant:
                return True
            atom_quantified = True
            if group_stack:
                group_stack[-1][0] = True
            continue
        if c == "|":
            atom_quantified = False
            atom_contains_quant = False
            i += 1
            continue
        i += 1
        atom_quantified = False
        atom_contains_quant = False
    return False


def _skip_charclass(pattern: str, start: int) -> int:
    """Return the index just past the closing ``]`` of the class at ``start``.

    Inside a character class ``[`` is a literal and only an unescaped ``]``
    closes it. A ``]`` immediately after ``[`` or ``[^`` is a literal member.
    """
    i = start + 1
    n = len(pattern)
    if i < n and pattern[i] == "^":
        i += 1
    if i < n and pattern[i] == "]":
        i += 1  # literal ']' as the first member
    while i < n:
        c = pattern[i]
        if c == "\\":
            i += 2
            continue
        if c == "]":
            return i + 1
        i += 1
    return i  # Unterminated; let re.compile report the error.


def _skip_group_header(
    pattern: str, start: int, verbose_before: bool
) -> tuple[int, bool, bool, bool]:
    """Parse the optional ``(?...)`` header beginning at ``pattern[start] == '('``.

    Returns ``(index, is_flag_group, verbose_after, atomic)``:

    - ``index``: position to continue scanning from. For groups with a body it
      points at the start of the body; for flag-only groups and backrefs it
      points just past the ``)``.
    - ``is_flag_group``: True for ``(?flags)`` and ``(?P=NAME)`` (no body).
    - ``verbose_after``: whether verbose mode is active inside this group's body,
      derived from ``verbose_before`` toggled by any ``x``/``-x`` in the header.
    - ``atomic``: True for atomic groups ``(?>...)``.
    """
    n = len(pattern)
    i = start + 1
    if i >= n or pattern[i] != "?":
        return i, False, verbose_before, False  # plain '(' group
    i += 1  # consume '?'
    if i >= n:
        return i, False, verbose_before, False
    c = pattern[i]
    if c == "P" and i + 1 < n:
        nxt = pattern[i + 1]
        if nxt == "=":
            # (?P=NAME) backref: no body.
            return _consume_to_close(pattern, i), True, verbose_before, False
        if nxt == "<":
            # (?P<NAME>...): consume the name up to '>'.
            j = pattern.find(">", i + 2)
            return (j + 1 if j != -1 else n), False, verbose_before, False
    if c == "<" and i + 1 < n and pattern[i + 1] in "=!":
        return i + 2, False, verbose_before, False  # (?<= or (?<! : body follows
    if c in "=!":
        return i + 1, False, verbose_before, False  # (?= or (?! : body follows
    if c == ">":
        # (?>...) atomic group: body follows, no flag toggling.
        return i + 1, False, verbose_before, True
    if c == "(":
        # (?(cond)yes|no): conditional. Treat as a plain group (no header skip).
        return i, False, verbose_before, False
    # (?[flags][flags:body]) — scan an optional leading '-' clear-set, then a
    # sequence of set/unset flags like 'imsx' or '-x'.
    verbose = verbose_before
    j = i
    while j < n and (pattern[j] in _GROUP_FLAGS or pattern[j] == "-"):
        ch = pattern[j]
        if ch == "x" and (j == i or pattern[j - 1] != "-"):
            verbose = True
        elif ch == "x" and j > i and pattern[j - 1] == "-":
            verbose = False
        j += 1
    if j < n and pattern[j] == ":":
        return j + 1, False, verbose, False  # (?flags:body)
    if j < n and pattern[j] == ")":
        return j + 1, True, verbose, False  # (?flags)
    return i, False, verbose_before, False


def _consume_to_close(pattern: str, i: int) -> int:
    """Return the index just past the next unescaped ``)`` at or after ``i``."""
    n = len(pattern)
    while i < n:
        if pattern[i] == ")":
            return i + 1
        if pattern[i] == "\\":
            i += 2
        else:
            i += 1
    return i
