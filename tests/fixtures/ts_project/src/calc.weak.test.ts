import { it } from "vitest";
import { clamp, isEven, total } from "./calc";

it("smoke", () => {
  clamp(5, 0, 10);
  isEven(2);
  total([1, 2]);
});
