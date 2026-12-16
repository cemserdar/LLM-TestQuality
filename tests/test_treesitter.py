from pathlib import Path

import pytest

from testquality import treesitter as ts
from testquality.languages import Lang

CSHARP = """\
namespace Demo;

public class Shop
{
    public Shop() { }

    [Obsolete("x", 3)]
    public decimal Price(int qty, bool vip)
    {
        if (qty <= 0 && !vip) throw new ArgumentException("qty");
        var total = qty * 10m;
        foreach (var i in Enumerable.Range(0, qty)) { total += 1; }
        var label = vip ? "vip" : "std";
        var count = items.Where(x => x > 1 || x < -1).Count();
        switch (qty)
        {
            case 1: return 1;
            case 2: return 2;
            default: return total;
        }
    }

    public string Kind(int n) => n switch { 1 => "one", 2 => "two", _ => "many" };

    public string Greet(string name) => "Hi " + name;

    public bool Flag() => true;
}
"""

JAVA = """\
package demo;

class Shop {
    Shop() {}

    @Deprecated(since = "3")
    int price(int qty, boolean vip) {
        if (qty <= 0 || !vip) { throw new IllegalArgumentException(); }
        for (int i : list) { qty += i; }
        while (qty > 100) { qty /= 2; }
        try { qty = qty * 2; } catch (RuntimeException e) { qty = 0; }
        switch (qty) { case 1: return 1; default: return qty; }
    }

    String greet(String name) { return "Hi " + name; }

    boolean flag() { return false; }
}
"""

TYPESCRIPT = """\
// yorum satırı
/* blok
   yorum */
export const discount = (price: number, vip: boolean): number => {
  if (price > 100 && vip) return price * 0.8;
  return vip ? price - 5 : price;
};

export function label(n: number): string {
  switch (n) {
    case 1: return "one";
    default: return "x" + n;
  }
}

class Cart {
  total(items: number[]): number {
    return items.reduce((a, b) => a + b, 0) ?? 0;
  }
}

[1, 2].map(function (x) { return x; });
"""

JAVASCRIPT = """\
function isAdult(age) {
  return age >= 18 && age !== 99;
}
const obj = { run: function () { do { i++; } while (i < 3); return !done; } };
function outer() { function inner(a) { if (a) { return 1; } } return inner; }
"""


def _metrics(source: str, lang: Lang, path: str | None = None) -> dict[str, int]:
    tree = ts.parse(source, lang, Path(path) if path else None)
    assert ts.first_error(tree) is None
    return {m.name: m.complexity for m in ts.function_metrics(tree)}


def test_csharp_metrics() -> None:
    metrics = _metrics(CSHARP, Lang.csharp)
    # if + && + foreach + ?: + lambda'daki || (lambda ayrı fonksiyon sayılmaz) + 2 case
    assert metrics == {"Shop": 1, "Price": 8, "Kind": 4, "Greet": 1, "Flag": 1}


def test_java_metrics() -> None:
    metrics = _metrics(JAVA, Lang.java)
    # if + || + for + while + catch + case 1 (default sayılmaz)
    assert metrics == {"Shop": 1, "price": 7, "greet": 1, "flag": 1}


def test_typescript_metrics_and_lines() -> None:
    tree = ts.parse(TYPESCRIPT, Lang.typescript)
    metrics = {m.name: m for m in ts.function_metrics(tree)}
    # Değişkene atanmamış anonim fonksiyonlar ayrı ölçülmez.
    assert set(metrics) == {"discount", "label", "total"}
    assert metrics["discount"].complexity == 4  # if + && + ?:
    assert metrics["discount"].line == 4 and metrics["discount"].length == 4
    assert metrics["label"].complexity == 2  # case 1
    assert metrics["total"].complexity == 2  # ??


def test_switch_default_is_not_a_branch() -> None:
    java = (
        "class A { int f(int x) { switch (x) { case 1: case 2: return 1; default: return 0; } } }"
    )
    assert _metrics(java, Lang.java) == {"f": 3}
    cs = "class A { int F(int x) { switch (x) { case 1: return 1; default: return 0; } } }"
    assert _metrics(cs, Lang.csharp) == {"F": 2}
    js = "function f(x) { switch (x) { case 1: return 1; default: return 0; } }"
    assert _metrics(js, Lang.javascript) == {"f": 2}


def test_javascript_metrics() -> None:
    metrics = _metrics(JAVASCRIPT, Lang.javascript)
    assert metrics == {"isAdult": 2, "run": 2, "outer": 1, "inner": 2}


def test_tsx_uses_tsx_grammar() -> None:
    source = "export const A = (p: { n: number }) => <div>{p.n > 1 ? 'a' : 'b'}</div>;\n"
    assert ts.first_error(ts.parse(source, Lang.typescript, Path("a.ts"))) is not None
    assert _metrics(source, Lang.typescript, "a.tsx") == {"A": 2}


def test_syntax_error_reports_line() -> None:
    tree = ts.parse("class A {\n  void f( {\n}\n", Lang.java)
    error = ts.first_error(tree)
    assert error is not None and "satır" in error


def test_parse_rejects_python() -> None:
    with pytest.raises(ValueError, match="tree-sitter"):
        ts.parse("x = 1", Lang.python)


def test_count_loc_skips_comments_and_blanks() -> None:
    assert ts.count_loc(TYPESCRIPT) == 16
    assert ts.count_loc("/* a */\nint x;\n/*\n*/\n  // c\n\nint y; /* t */\n") == 2


def _descriptions(source: str, lang: Lang) -> list[tuple[int, str]]:
    return [(m.line, m.description) for m in ts.find_mutants(source, lang)]


def test_csharp_mutants() -> None:
    found = _descriptions(CSHARP, Lang.csharp)
    assert (10, "`<=` -> `<`") in found
    assert (10, "`&&` -> `||`") in found
    assert (10, "`!` kaldırıldı") in found
    assert (10, "`0` -> `1`") in found
    assert (11, "`*` -> `/`") in found
    assert (12, "`+=` -> `-=`") in found
    assert (14, "`||` -> `&&`") in found
    assert (27, "`true` -> `false`") in found
    # String birleştirme (25), attribute argümanları (7), switch ifadesi desenleri (23)
    # ve case etiketleri mutasyona uğramaz; `case 1: return 1;` için yalnızca dönüş değeri.
    assert not any(line in (7, 23, 25) for line, _ in found)
    assert found.count((17, "`1` -> `2`")) == 1


def test_java_mutants() -> None:
    found = _descriptions(JAVA, Lang.java)
    assert (8, "`||` -> `&&`") in found
    assert (8, "`!` kaldırıldı") in found
    assert (9, "`+=` -> `-=`") in found
    assert (10, "`/=` -> `*=`") in found
    assert (10, "`100` -> `101`") in found
    assert (17, "`false` -> `true`") in found
    assert not any(line in (6, 15) for line, _ in found)


def test_javascript_mutants() -> None:
    found = _descriptions(JAVASCRIPT, Lang.javascript)
    assert found[:4] == [
        (2, "`&&` -> `||`"),
        (2, "`>=` -> `>`"),
        (2, "`18` -> `19`"),
        (2, "`!==` -> `===`"),
    ]
    assert (4, "`<` -> `<=`") in found and (4, "`!` kaldırıldı") in found


def test_non_integer_numbers_are_not_mutated() -> None:
    assert _descriptions("const x = 0.5 * 1e3;\n", Lang.javascript) == [(1, "`*` -> `/`")]


def test_mutate_applies_single_edit() -> None:
    source = "const ok = (a) => !a && a >= 18; // ğ\n"
    mutants = ts.find_mutants(source, Lang.typescript)
    assert [m.index for m in mutants] == list(range(len(mutants)))
    results = [ts.mutate(source, m.index, Lang.typescript) for m in mutants]
    assert results == [
        "const ok = (a) => !a || a >= 18; // ğ\n",
        "const ok = (a) => a && a >= 18; // ğ\n",
        "const ok = (a) => !a && a > 18; // ğ\n",
        "const ok = (a) => !a && a >= 19; // ğ\n",
    ]
    with pytest.raises(IndexError):
        ts.mutate(source, len(mutants), Lang.typescript)
    with pytest.raises(IndexError):
        ts.mutate(source, -1, Lang.typescript)


def test_mutants_in_csharp_unary_prefix() -> None:
    source = "class A { bool F(bool b) => !b; }"
    [mutant] = ts.find_mutants(source, Lang.csharp)
    assert ts.mutate(source, mutant.index, Lang.csharp) == "class A { bool F(bool b) => b; }"
