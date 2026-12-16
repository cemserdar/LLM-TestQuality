export function clamp(value: number, low: number, high: number): number {
  if (low > high) {
    throw new RangeError("low > high");
  }
  if (value < low) {
    return low;
  }
  if (value > high) {
    return high;
  }
  return value;
}

export const isEven = (n: number): boolean => n % 2 === 0;

export function total(items: number[]): number {
  let result = 0;
  for (const item of items) {
    result += item;
  }
  return result;
}
