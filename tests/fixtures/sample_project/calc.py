"""Örnek modül: testlerde hedef olarak kullanılır."""


def clamp(value: int, low: int, high: int) -> int:
    if low > high:
        raise ValueError("low > high")
    if value < low:
        return low
    if value > high:
        return high
    return value


def is_even(n: int) -> bool:
    return n % 2 == 0


def total(items: list[int]) -> int:
    result = 0
    for item in items:
        result += item
    return result
