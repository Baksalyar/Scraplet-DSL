import pytest

from scraplet_dsl.errors import ExecutionError
from scraplet_dsl.regex_utils import compile_safe_regex

# Patterns that are nested-repeat (catastrophic-backtracking) shapes and must be
# rejected by the safety guard. These are the regressions the guard exists for.
NESTED_QUANT_PATTERNS = [
    r"^(a+)+$",  # anchored capturing group
    r"(?:a+)+",  # non-capturing group
    r"(?P<n>a+)+",  # named group
    r"(a+|b)+",  # alternation inside repeated group
    r"(a{2,5})+",  # bounded repeat inside repeated group
    r"(?:[a-c]+)+",  # character class inside repeated group
]

# Safe patterns that must pass the guard despite containing quantifiers.
SAFE_PATTERNS = [
    r"a+",
    r"(ab)+",
    r"(?P<w>[a-z]+)-(\d+)",
    r"^https://([^/]+)/.*$",
    r"channel_id=([A-Za-z0-9]+)",
    r"[a+b]*",
    r"\(a\)+",
    r"(a|b)+",
    r"(?:ab|cd)+",
    r"([\w-])+",
    r"(a){2,3}",
    r"(foo)?(bar)+",
]

# Possessive quantifiers and atomic groups suppress backtracking, so a quantifier
# stacked on top of them does not add ReDoS risk and must be accepted.
POSSESSIVE_AND_ATOMIC_PATTERNS = [
    r"a++",
    r"a{2,3}+",
    r"(a++)",
    r"(a+)++",
    r"(?>a+)+",
    r"(?>a+)b",
]


@pytest.mark.parametrize("pattern", NESTED_QUANT_PATTERNS)
def test_compile_safe_regex_rejects_nested_quantifiers(pattern: str) -> None:
    with pytest.raises(ExecutionError, match="nested repeated subpatterns are not allowed"):
        compile_safe_regex(pattern, label="test")


@pytest.mark.parametrize("pattern", SAFE_PATTERNS)
def test_compile_safe_regex_accepts_safe_patterns(pattern: str) -> None:
    # Should not raise.
    compile_safe_regex(pattern, label="test")


@pytest.mark.parametrize("pattern", POSSESSIVE_AND_ATOMIC_PATTERNS)
def test_compile_safe_regex_accepts_possessive_and_atomic(pattern: str) -> None:
    # Possessive quantifiers and atomic groups suppress backtracking, so they do
    # not form a catastrophic-backtracking shape even when stacked.
    compile_safe_regex(pattern, label="test")


def test_compile_safe_regex_includes_label_in_message() -> None:
    with pytest.raises(
        ExecutionError,
        match=r"unsafe regex\.pattern regex '\^\(a\+\)\+\$': nested repeated subpatterns",
    ):
        compile_safe_regex(r"^(a+)+$", label="regex.pattern regex")


def test_compile_safe_regex_reports_invalid_regex() -> None:
    with pytest.raises(ExecutionError, match=r"invalid test"):
        compile_safe_regex(r"(unterminated", label="test")


def test_compile_safe_regex_honours_verbose_mode_comments() -> None:
    # In verbose mode, '#' starts a comment to end of line, so a '+' inside a
    # comment is not a quantifier and must not trigger the guard.
    pattern = "(?x:a  b   # plus sign '+' in a comment \n)+"
    compile_safe_regex(pattern, label="test")


def test_compile_safe_regex_still_flags_nested_under_verbose() -> None:
    # Whitespace is ignored in verbose mode, so this collapses to (a+)+ and
    # remains a nested repeat.
    pattern = "(?x:a  +  # comment \n)+"
    with pytest.raises(ExecutionError, match="nested repeated subpatterns"):
        compile_safe_regex(pattern, label="test")


def test_compile_safe_regex_still_flags_global_verbose_nested() -> None:
    # A global (?x) flag enables verbose for the rest of the pattern; ( \w+ ) +
    # is still a nested-quantifier shape.
    pattern = r"(?x)  ( \w+  )  +  # group of word chars repeated"
    with pytest.raises(ExecutionError, match="nested repeated subpatterns"):
        compile_safe_regex(pattern, label="test")
