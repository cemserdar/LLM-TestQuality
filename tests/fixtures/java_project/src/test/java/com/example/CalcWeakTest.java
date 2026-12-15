package com.example;

import java.util.List;
import org.junit.jupiter.api.Test;

class CalcWeakTest {
    @Test
    void smoke() {
        Calc.clamp(5, 0, 10);
        Calc.isEven(2);
        Calc.total(List.of(1, 2));
    }
}
