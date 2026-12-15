import { describe, expect, it } from "vitest";
import { clamp, isEven, total } from "./calc";

describe("clamp", () => {
  it.each([
    [5, 0, 10, 5],
    [-1, 0, 10, 0],
    [0, 0, 10, 0],
    [11, 0, 10, 10],
    [10, 0, 10, 10],
    [9, 3, 3, 3],
  ])("clamp(%i, %i, %i) = %i", (value, low, high, expected) => {
    expect(clamp(value, low, high)).toBe(expected);
  });

  it("rejects inverted bounds", () => {
    expect(() => clamp(1, 5, 0)).toThrow(RangeError);
  });
});

describe("isEven / total", () => {
  it("detects even numbers", () => {
    expect(isEven(2)).toBe(true);
    expect(isEven(0)).toBe(true);
    expect(isEven(3)).toBe(false);
  });

  it("sums items", () => {
    expect(total([1, 2, 3])).toBe(6);
    expect(total([])).toBe(0);
  });
});
