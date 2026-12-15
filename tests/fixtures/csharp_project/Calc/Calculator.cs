namespace Calc;

public static class Calculator
{
    public static int Clamp(int value, int low, int high)
    {
        if (low > high)
        {
            throw new ArgumentException("low > high");
        }
        if (value < low)
        {
            return low;
        }
        if (value > high)
        {
            return high;
        }
        return value;
    }

    public static bool IsEven(int n) => n % 2 == 0;

    public static int Total(IEnumerable<int> items)
    {
        var result = 0;
        foreach (var item in items)
        {
            result += item;
        }
        return result;
    }
}
