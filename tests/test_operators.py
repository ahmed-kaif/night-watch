# Ticket 02: every operator of the rule language (SPEC section 7, Operators),
# with the strict missing / null / wrong-type rules.
import pytest

from app.evaluator import Ctx, eval_cond


def ctx_with(**fields) -> Ctx:
    """A context whose event carries the given fields, read as event.<name>."""
    return Ctx(evt=dict(fields), history=[], balance_before=0, confirmed_fraud=set(), feature=lambda name: None)


def leaf(op: str, value=None) -> dict:
    cond = {"fact": "event.x", "op": op}
    if op != "is_missing":
        cond["value"] = value
    return cond


def run(cond: dict, **fields) -> bool:
    return eval_cond(cond, ctx_with(**fields))


ALL_BUT_MISSING = [
    ("eq", 1), ("neq", 1), ("gt", 1), ("gte", 1), ("lt", 1), ("lte", 1),
    ("in", [1, "a"]), ("not_in", [1, "a"]), ("contains_any", ["a"]),
]


@pytest.mark.parametrize("op,value", ALL_BUT_MISSING)
def test_every_operator_is_false_on_missing_fact(op, value):
    assert run(leaf(op, value)) is False


@pytest.mark.parametrize("op,value", ALL_BUT_MISSING)
def test_every_operator_is_false_on_null_fact(op, value):
    assert run(leaf(op, value), x=None) is False


@pytest.mark.parametrize("op,value", ALL_BUT_MISSING)
def test_negation_of_missing_fact_is_true(op, value):
    assert run({"not": leaf(op, value)}) is True


def test_is_missing_on_absent_null_and_present():
    assert run(leaf("is_missing")) is True
    assert run(leaf("is_missing"), x=None) is True
    assert run(leaf("is_missing"), x="") is False
    assert run(leaf("is_missing"), x=0) is False
    assert run(leaf("is_missing"), x=False) is False


def test_neq_is_false_on_wrong_type():
    assert run(leaf("neq", 1), x="1") is False
    assert run(leaf("neq", "1"), x=1) is False


def test_not_in_is_false_when_fact_type_matches_no_element():
    # SPEC 7: every op except is_missing is false on a wrong-type fact, "including neq and not_in".
    assert run(leaf("not_in", [1, 2]), x="7") is False
    assert run(leaf("not_in", ["7000"]), x=7000) is False
    assert run({"not": leaf("not_in", [1, 2])}, x="7") is True


def test_not_in_with_mixed_list_checks_same_type_elements():
    assert run(leaf("not_in", [1, "a"]), x="b") is True
    assert run(leaf("not_in", [1, "a"]), x="a") is False
    assert run(leaf("not_in", [1, "a"]), x=True) is False


def test_eq_neq_same_type():
    assert run(leaf("eq", "abc"), x="abc") is True
    assert run(leaf("eq", "abc"), x="ABC") is False  # strings exact
    assert run(leaf("neq", "abc"), x="ABC") is True
    assert run(leaf("eq", 7000), x="7000") is False
    assert run(leaf("eq", True), x=True) is True
    assert run(leaf("neq", False), x=True) is True


def test_true_never_equals_one():
    assert run(leaf("eq", 1), x=True) is False
    assert run(leaf("eq", True), x=1) is False
    assert run(leaf("neq", 1), x=True) is False
    assert run(leaf("eq", 0), x=False) is False


@pytest.mark.parametrize("op,fact,expected", [
    ("gt", 6, True), ("gt", 5, False),
    ("gte", 5, True), ("gte", 4, False),
    ("lt", 4, True), ("lt", 5, False),
    ("lte", 5, True), ("lte", 6, False),
])
def test_numeric_operators(op, fact, expected):
    assert run(leaf(op, 5), x=fact) is expected


@pytest.mark.parametrize("op", ["gt", "gte", "lt", "lte"])
@pytest.mark.parametrize("fact", [True, False, "9", [9], {"a": 9}])
def test_numeric_operators_reject_non_number_facts(op, fact):
    assert run(leaf(op, 5), x=fact) is False
    assert run({"not": leaf(op, 5)}, x=fact) is True


def test_values_above_32_bits_compare_correctly():
    big = 2**40 + 1
    assert run(leaf("gt", 2**40), x=big) is True
    assert run(leaf("lte", 2**40), x=big) is False
    assert run(leaf("eq", big), x=big) is True
    assert run(leaf("eq", big), x=big - 1) is False
    assert run(leaf("in", [big]), x=big) is True
    assert run(leaf("gte", 2**63), x=2**64) is True


def test_in_and_not_in():
    assert run(leaf("in", ["A", "B"]), x="B") is True
    assert run(leaf("in", ["A", "B"]), x="C") is False
    assert run(leaf("not_in", ["A", "B"]), x="C") is True
    assert run(leaf("not_in", ["A", "B"]), x="A") is False


def test_in_element_of_another_type_never_matches():
    assert run(leaf("in", [1, "x"]), x=True) is False
    assert run(leaf("in", [True]), x=1) is False
    assert run(leaf("in", ["7000"]), x=7000) is False
    assert run(leaf("not_in", [1]), x=True) is False  # boolean fact, number list: wrong type


@pytest.mark.parametrize("fact", [[1], {"a": 1}])
def test_in_and_not_in_are_false_on_array_or_object_fact(fact):
    assert run(leaf("in", [[1], {"a": 1}]), x=fact) is False
    assert run(leaf("not_in", ["x"]), x=fact) is False


def test_empty_lists():
    assert run(leaf("in", []), x="a") is False
    assert run(leaf("not_in", []), x="a") is True
    assert run(leaf("contains_any", []), x="a") is False


def test_empty_groups():
    assert run({"all": []}) is True
    assert run({"any": []}) is False
    assert run({"not": {"all": []}}) is False
    assert run({"not": {"any": []}}) is True


def test_contains_any_lower_case_both_sides():
    assert run(leaf("contains_any", ["GIFT"]), x="buy a gift card") is True
    assert run(leaf("contains_any", ["gift"]), x="BUY A GIFT CARD") is True
    assert run(leaf("contains_any", ["crypto", "loan"]), x="rent") is False


def test_contains_any_normalizes_nfc_both_sides():
    composed = "café"      # é as one code point
    decomposed = "café"   # e + combining acute
    assert run(leaf("contains_any", [composed]), x="my " + decomposed + " bill") is True
    assert run(leaf("contains_any", [decomposed]), x="MY " + composed.upper()) is True


def test_contains_any_empty_string_element_matches_any_present_string():
    assert run(leaf("contains_any", [""]), x="anything") is True
    assert run(leaf("contains_any", [""]), x="") is True
    assert run(leaf("contains_any", [""])) is False
    assert run(leaf("contains_any", [""]), x=None) is False


def test_contains_any_needs_string_fact_and_skips_non_string_elements():
    assert run(leaf("contains_any", ["1"]), x=1) is False
    assert run(leaf("contains_any", ["true"]), x=True) is False
    assert run(leaf("contains_any", [1, None]), x="1") is False


def test_nested_all_any_not():
    cond = {"all": [
        {"any": [leaf("eq", "A"), {"fact": "event.y", "op": "gte", "value": 10}]},
        {"not": {"fact": "event.z", "op": "is_missing"}},
    ]}
    assert run(cond, x="B", y=10, z=0) is True
    assert run(cond, x="A", z="") is True
    assert run(cond, x="B", y=9, z=0) is False
    assert run(cond, x="A") is False
