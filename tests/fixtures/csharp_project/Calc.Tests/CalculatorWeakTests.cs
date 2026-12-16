using Calc;

namespace Calc.Tests;

public class CalculatorWeakTests
{
    [Fact]
    public void Smoke()
    {
        Calculator.Clamp(5, 0, 10);
        Calculator.IsEven(2);
        Calculator.Total([1, 2]);
    }
}
