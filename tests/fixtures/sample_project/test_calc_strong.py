import pytest

from calc import clamp, is_even, total


@pytest.mark.parametrize(
    ("value", "expected"), [(-1, 0), (0, 0), (5, 5), (10, 10), (11, 10)]
)
def test_clamp(value, expected):
    assert clamp(value, 0, 10) == expected


def test_clamp_invalid_range():
    with pytest.raises(ValueError):
        clamp(1, 5, 0)


def test_clamp_equal_bounds():
    assert clamp(3, 3, 3) == 3


@pytest.mark.parametrize(("n", "expected"), [(0, True), (1, False), (2, True), (3, False)])
def test_is_even(n, expected):
    assert is_even(n) is expected


def test_total():
    assert total([]) == 0
    assert total([1, 2, 3]) == 6
    assert total([5]) == 5
