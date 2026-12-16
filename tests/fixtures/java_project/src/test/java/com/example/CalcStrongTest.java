package com.example;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.api.Test;

class CalcStrongTest {
    @ParameterizedTest
    @CsvSource({"5,0,10,5", "-1,0,10,0", "0,0,10,0", "11,0,10,10", "10,0,10,10", "9,3,3,3"})
    void clamp(int value, int low, int high, int expected) {
        assertEquals(expected, Calc.clamp(value, low, high));
    }

    @Test
    void clampRejectsInvertedBounds() {
        assertThrows(IllegalArgumentException.class, () -> Calc.clamp(1, 5, 0));
    }

    @Test
    void isEven() {
        assertTrue(Calc.isEven(2));
        assertTrue(Calc.isEven(0));
        assertFalse(Calc.isEven(3));
    }

    @Test
    void total() {
        assertEquals(6, Calc.total(List.of(1, 2, 3)));
        assertEquals(0, Calc.total(List.of()));
    }
}
