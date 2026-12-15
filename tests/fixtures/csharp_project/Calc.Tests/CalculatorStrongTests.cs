using Calc;

namespace Calc.Tests;

public class CalculatorStrongTests
{
    [Theory]
    [InlineData(5, 0, 10, 5)]
    [InlineData(-1, 0, 10, 0)]
    [InlineData(0, 0, 10, 0)]
    [InlineData(11, 0, 10, 10)]
    [InlineData(10, 0, 10, 10)]
    public void Clamp_ReturnsValueWithinBounds(int value, int low, int high, int expected) =>
        Assert.Equal(expected, Calculator.Clamp(value, low, high));

    [Fact]
    public void Clamp_Throws_WhenLowGreaterThanHigh() =>
        Assert.Throws<ArgumentException>(() => Calculator.Clamp(1, 5, 0));

    [Fact]
    public void Clamp_AllowsEqualBounds() => Assert.Equal(3, Calculator.Clamp(9, 3, 3));

    [Theory]
    [InlineData(2, true)]
    [InlineData(3, false)]
    [InlineData(0, true)]
    public void IsEven(int n, bool expected) => Assert.Equal(expected, Calculator.IsEven(n));

    [Fact]
    public void Total_SumsItems()
    {
        Assert.Equal(6, Calculator.Total([1, 2, 3]));
        Assert.Equal(0, Calculator.Total([]));
    }
}
