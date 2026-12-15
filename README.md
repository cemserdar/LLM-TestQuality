# LLM-TestQuality

[![CI](https://github.com/cemserdar/LLM-TestQuality/actions/workflows/ci.yml/badge.svg)](https://github.com/cemserdar/LLM-TestQuality/actions/workflows/ci.yml)
![Languages](https://img.shields.io/badge/languages-C%23%20%7C%20Java%20%7C%20TypeScript%20%7C%20JavaScript%20%7C%20Python-blue)
![Coverage](https://img.shields.io/badge/coverage-96%25-brightgreen)
![Model](https://img.shields.io/badge/LLM-Claude%20Opus%205.5-orange)
![License](https://img.shields.io/badge/license-MIT-green)

**An LLM-powered CLI that reviews code quality, generates unit tests, and measures how good your tests really are, for C#, Java, TypeScript, JavaScript and Python.**

Most AI test generators stop at "the tests pass". LLM-TestQuality closes the loop: it runs the
generated tests, feeds failures and uncovered lines back to the model, and grades any test suite
with **mutation testing**, so a suite with 100% coverage but no real assertions still scores low.

## Features

| Command | What it does |
|---|---|
| `tq analyze <path>` | Per-function cyclomatic complexity (+ Ruff lint for Python) + Claude code review → 0-100 quality score |
| `tq generate <source file>` | Generates unit tests in your project's framework, **builds and runs them**, and iterates on compile errors, failures and uncovered lines until a coverage target is met |
| `tq evaluate <source file> -t <tests>` | Grades a test suite: line coverage + **parallel mutation testing** + Claude test review |

## Supported languages

The language is detected from the file extension; `tq analyze` on a folder handles mixed repositories.

| Language | Test runner | Frameworks | Coverage | Mutation engine |
|---|---|---|---|---|
| **C#** (`.cs`) | `dotnet test` | xUnit, NUnit, MSTest | coverlet (Cobertura) | tree-sitter |
| **Java** (`.java`) | Maven (Surefire), Gradle | JUnit 5, JUnit 4 | JaCoCo | tree-sitter |
| **TypeScript** (`.ts`, `.tsx`) | Vitest, Jest | Vitest, Jest | v8 / istanbul (Cobertura) | tree-sitter |
| **JavaScript** (`.js`, `.mjs`, `.jsx`) | Vitest, Jest | Vitest, Jest | v8 / istanbul (Cobertura) | tree-sitter |
| **Python** (`.py`) | pytest | pytest | pytest-cov | `ast` |

Project requirements (the tool uses your existing setup, nothing is installed into your project):

- **C#:** a test project referencing the code under test (`dotnet new xunit -o MyApp.Tests && dotnet add MyApp.Tests reference MyApp`). `coverlet.collector` is included in the default xUnit/NUnit/MSTest templates. Generated tests go to `<TestProject>/<Class>GeneratedTests.cs`.
- **Java:** `pom.xml` (JaCoCo is attached on the command line, no pom change needed) or Gradle (coverage when the `jacoco` plugin is applied). Generated tests go to `src/test/java/<package>/<Class>GeneratedTest.java`.
- **TypeScript / JavaScript:** `vitest` (+ `@vitest/coverage-v8` for coverage) or `jest` in `package.json`. Generated tests go next to the source as `<name>.generated.test.ts`.

- Structured LLM output validated with Pydantic schemas (no fragile text parsing)
- Built-in mutation engine for every language (`<`→`<=`, `+`→`-`, `&&`→`||`, `!x`→`x`, `true`→`false`, `n`→`n+1`, …), run in parallel isolated workspace copies; your source files are never modified. Mutants that do not compile are reported separately and excluded from the score
- CI-ready: `--min-score` exit codes, JSON and Markdown reports for PR comments
- Works offline with `--no-llm` (static analysis, coverage, mutation)

## How it works

```
             ┌──────────────┐   source + lint + complexity   ┌─────────────┐
 tq analyze ─┤ tree-sitter  ├───────────────────────────────▶│             │
             └──────────────┘                                │   Claude    │
                                                             │ Opus 5.5    │
 tq generate ──▶ prompt ──▶ tests ──▶ build + run + cov ──┐  │ (structured │
                   ▲   (dotnet test / mvn / vitest / ...) │  │   output)   │
                   └── compile errors, failures, gaps ◀───┘  │             │
                                                             │             │
 tq evaluate ──▶ coverage ──▶ mutation testing ──▶ survivors ─▶ test review│
                                                             └─────────────┘
```

## Tech stack

Anthropic SDK 2.x (Claude Opus 5.5: structured outputs, adaptive thinking, effort control, streaming,
server-side refusal fallback) · tree-sitter (C#, Java, TypeScript, JavaScript parsing) · .NET SDK /
Maven / Gradle / Vitest / Jest integration · Cobertura, JaCoCo, TRX and JUnit XML report parsing ·
Pydantic v2 · Typer + Rich · mypy `--strict` · GitHub Actions

## Quickstart

```bash
uv tool install git+https://github.com/cemserdar/LLM-TestQuality
ant auth login                # or: export ANTHROPIC_API_KEY=...

tq analyze src/                                   # any mix of .cs / .java / .ts / .js / .py

# C# (.NET)
tq generate src/Shop/PriceCalculator.cs --coverage 95
tq evaluate src/Shop/PriceCalculator.cs -t tests/Shop.Tests/PriceCalculatorTests.cs

# Java (Maven)
tq evaluate src/main/java/com/acme/Cart.java -t src/test/java/com/acme/CartTest.java

# TypeScript (Vitest / Jest)
tq generate src/cart.ts
tq evaluate src/cart.ts -t src/cart.test.ts --mutants 50
```

## Example output

```
$ tq evaluate Calc/Calculator.cs -t Calc.Tests/CalculatorWeakTests.cs --no-llm
                  Test quality
┏━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Metric         ┃                        Value ┃
┡━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ Tests          │ 1 passed, 0 failed, 0 errors │
│ Line coverage  │                        71.4% │
│ Mutation score │           0.0% (0/9 killed)  │
│ Overall score  │                           31 │
└────────────────┴──────────────────────────────┘
Surviving mutants (changes the tests did not notice):
  line 7: `>` -> `>=`
  line 22: `==` -> `!=`
  line 29: `+=` -> `-=`
```

71% coverage, yet zero mutants killed: the tests execute the code but assert nothing.
The same class with a proper xUnit suite scores 100% coverage and a 78% mutation score (the two
survivors are equivalent mutants). The same fixtures exist for Java and TypeScript and give the same picture.

## Scoring

- **analyze:** 40% static score (lint density, complexity) + 60% Claude review
- **evaluate:** 30% coverage + 40% mutation score + 30% Claude review (weights rebalance when a component is off; failing tests score 0)

## Development

```bash
uv sync
uv run ruff check src tests && uv run mypy && uv run pytest -m "not integration"
uv run pytest -m integration    # needs dotnet, mvn and npm; real builds of the C#/Java/TS fixtures
```

150+ tests (LLM calls are faked, no API key needed), 96% line coverage; the language adapters
(`languages`, `toolchains`, `treesitter`) are at 99-100% coverage and 86-94% mutation score,
measured with the tool itself. CI runs the unit suite on Python 3.12/3.13 and the end-to-end suite
against real .NET 8, Maven and Vitest projects.

## Türkçe özet

LLM-TestQuality; C#, Java, TypeScript, JavaScript ve Python projelerinde Claude ile kod kalitesini
analiz eden, projenin kendi test çatısında (xUnit/NUnit/MSTest, JUnit, Vitest/Jest, pytest) birim
testi üreten, testleri derleyip çalıştırarak hata ve kapsam geri bildirimiyle iyileştiren bir komut
satırı aracıdır. `tq evaluate` komutu mutasyon testiyle test paketinin gerçekten hata yakalayıp
yakalamadığını ölçer.

## License

MIT
