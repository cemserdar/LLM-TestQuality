from pathlib import Path

import pytest

from testquality.languages import (
    Lang,
    UnsupportedLanguageError,
    collect_sources,
    detect,
    is_test_file,
    require,
)


@pytest.mark.parametrize(
    ("name", "lang"),
    [
        ("a.py", Lang.python),
        ("A.cs", Lang.csharp),
        ("A.java", Lang.java),
        ("a.js", Lang.javascript),
        ("a.mjs", Lang.javascript),
        ("a.cjs", Lang.javascript),
        ("a.jsx", Lang.javascript),
        ("a.ts", Lang.typescript),
        ("a.mts", Lang.typescript),
        ("a.cts", Lang.typescript),
        ("a.tsx", Lang.typescript),
        ("A.CS", Lang.csharp),
        ("types.d.ts", None),
        ("a.go", None),
        ("README", None),
    ],
)
def test_detect(name: str, lang: Lang | None) -> None:
    assert detect(Path(name)) is lang


def test_display_names() -> None:
    assert [lang.display for lang in Lang] == ["Python", "C#", "Java", "JavaScript", "TypeScript"]


def test_require_rejects_unknown() -> None:
    assert require(Path("x.cs")) is Lang.csharp
    with pytest.raises(UnsupportedLanguageError, match=r"main\.go.*\.cs"):
        require(Path("main.go"))


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("test_calc.py", True),
        ("calc_test.py", True),
        ("conftest.py", True),
        ("calc.py", False),
        ("CalcTests.cs", True),
        ("CalcTest.cs", True),
        ("App.Tests/Helpers.cs", True),
        ("App.UnitTests/Helpers.cs", True),
        ("App/Calc.cs", False),
        ("CalcTest.java", True),
        ("CalcTests.java", True),
        ("CalcIT.java", True),
        ("src/test/java/Helper.java", True),
        ("src/main/java/Calc.java", False),
        ("calc.test.ts", True),
        ("calc.spec.js", True),
        ("__tests__/calc.ts", True),
        ("calc.ts", False),
        ("notes.txt", False),
    ],
)
def test_is_test_file(path: str, expected: bool) -> None:
    assert is_test_file(Path(path)) is expected


def test_collect_sources(tmp_path: Path) -> None:
    files = [
        "app/calc.py",
        "app/test_calc.py",
        "src/Calc.cs",
        "src/CalcTests.cs",
        "src/bin/Debug/Gen.cs",
        "src/obj/Gen.cs",
        "web/index.ts",
        "web/index.test.ts",
        "web/types.d.ts",
        "node_modules/lib/index.js",
        "java/src/main/java/A.java",
        "java/target/A.java",
        "README.md",
    ]
    for f in files:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("")
    found = [p.relative_to(tmp_path).as_posix() for p in collect_sources(tmp_path)]
    assert found == ["app/calc.py", "java/src/main/java/A.java", "src/Calc.cs", "web/index.ts"]


def test_collect_sources_single_file(tmp_path: Path) -> None:
    f = tmp_path / "CalcTests.cs"
    f.write_text("")
    assert collect_sources(f) == [f]


def test_collect_sources_ignores_skip_dirs_above_root(tmp_path: Path) -> None:
    root = tmp_path / "build" / "proj"
    root.mkdir(parents=True)
    (root / "a.ts").write_text("")
    assert collect_sources(root) == [root / "a.ts"]
