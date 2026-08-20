import pytest
from hypothesis import given
from hypothesis import strategies as st

from scraplet_dsl.errors import ExecutionError
from scraplet_dsl.variables import VarStore

TEMPLATE_KEYS = st.from_regex(r"[A-Za-z0-9_]+", fullmatch=True)
TEMPLATE_SCALARS = st.one_of(
    st.text(),
    st.integers(),
    st.floats(allow_nan=False, allow_infinity=False),
    st.booleans(),
)
TEMPLATE_VALUES = st.one_of(
    TEMPLATE_SCALARS,
    st.lists(TEMPLATE_SCALARS, max_size=4),
)


def test_require_rejects_missing_variable() -> None:
    with pytest.raises(ExecutionError, match=r"^Missing variable: absent$"):
        VarStore().require("absent")


@pytest.mark.parametrize("template", ["value=${absent}", "${absent}"])
def test_templates_reject_missing_variable(template: str) -> None:
    store = VarStore()

    with pytest.raises(ExecutionError, match=r"^Missing variable for template: absent$"):
        if template == "${absent}":
            store.template_value(template)
        else:
            store.template(template)


@given(TEMPLATE_KEYS, TEMPLATE_VALUES)
def test_template_preserves_generated_values(key: str, value: object) -> None:
    store = VarStore({key: value})

    assert store.template_value(f"${{{key}}}") == value
    rendered = ",".join(str(item) for item in value) if isinstance(value, list) else str(value)
    assert store.template(f"prefix=${{{key}}}") == f"prefix={rendered}"
