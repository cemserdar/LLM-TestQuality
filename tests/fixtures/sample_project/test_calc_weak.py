from calc import clamp, is_even, total


def test_smoke():
    clamp(5, 0, 10)
    is_even(2)
    total([1, 2])
