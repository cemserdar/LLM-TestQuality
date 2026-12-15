package com.example;

import java.util.List;

public final class Calc {
    private Calc() {}

    public static int clamp(int value, int low, int high) {
        if (low > high) {
            throw new IllegalArgumentException("low > high");
        }
        if (value < low) {
            return low;
        }
        if (value > high) {
            return high;
        }
        return value;
    }

    public static boolean isEven(int n) {
        return n % 2 == 0;
    }

    public static int total(List<Integer> items) {
        int result = 0;
        for (int item : items) {
            result += item;
        }
        return result;
    }
}
