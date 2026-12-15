# LLM-TestQuality

[![CI](https://github.com/cemserdar/LLM-TestQuality/actions/workflows/ci.yml/badge.svg)](https://github.com/cemserdar/LLM-TestQuality/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13-blue)
![Coverage](https://img.shields.io/badge/coverage-87%25-yellowgreen)
![Model](https://img.shields.io/badge/LLM-Claude%20Opus%205.5-orange)
![License](https://img.shields.io/badge/license-MIT-green)

**An LLM-powered CLI that reviews code quality, generates unit tests, and measures how good your tests really are.**

Most AI test generators stop at "the tests pass". LLM-TestQuality closes the loop: it runs the
generated tests, feeds failures and uncovered lines back to the model, and grades any test suite
with **mutation testing**, so a suite with 100% coverage but no real assertions still scores low.

## Features

| Command | What it does |
|---|---|
| `tq analyze <path>` | Ruff lint + per-function cyclomatic complexity + Claude code review → 0-100 quality score |
| `tq generate <module.py>` | Generates pytest tests, **runs them**, and iterates on failures and uncovered lines until a coverage target is met |
| `tq evaluate <module.py> -t <tests>` | Grades a test suite: line coverage + **parallel mutation testing** + Claude test review |

- Structured LLM output validated with Pydantic schemas (no fragile text parsing)
- Built-in, dependency-free AST mutation engine (`<`→`<=`, `+`→`-`, `and`→`or`, `return x`→`return None`, …), run in parallel isolated workspaces; your source files are never modified
- CI-ready: `--min-score` exit codes, JSON and Markdown reports for PR comments
- Works offline with `--no-llm` (static analysis, coverage, mutation)

## How it works

```
             ┌──────────────┐   source + lint + complexity   ┌─────────────┐
 tq analyze ─┤ ruff + AST   ├───────────────────────────────▶│             │
             └──────────────┘                                │   Claude    │
                                                             │ Opus 5.5    │
 tq generate ──▶ prompt ──▶ tests ──▶ pytest + coverage ──┐  │ (structured │
                   ▲                                      │  │   output)   │
                   └──── failures + uncovered lines ◀─────┘  │             │
                                                             │             │
 tq evaluate ──▶ coverage ──▶ mutation testing ──▶ survivors ─▶ test review│
                                                             └─────────────┘
```

## Tech stack

Python 3.12+ · uv · Typer + Rich · Pydantic v2 · Anthropic SDK 2.x (Claude Opus 5.5: structured outputs,
adaptive thinking, effort control, streaming, server-side refusal fallback) · ruff · pytest + pytest-cov ·
mypy `--strict` · GitHub Actions

## Quickstart

```bash
uv tool install git+https://github.com/cemserdar/LLM-TestQuality
ant auth login                # or: export ANTHROPIC_API_KEY=...

tq analyze src/
tq generate src/pkg/module.py --coverage 95
tq evaluate src/pkg/module.py -t tests/test_module.py --mutants 50
```

## Example output

```
$ tq evaluate calc.py -t test_calc_weak.py --no-llm
                  Test quality
┏━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Metric         ┃                        Value ┃
┡━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ Tests          │ 1 passed, 0 failed, 0 errors │
│ Line coverage  │                        80.0% │
│ Mutation score │           0.0% (0/8 killed)  │
│ Overall score  │                           34 │
└────────────────┴──────────────────────────────┘
Surviving mutants (changes the tests did not notice):
  line 5: `Gt` -> `GtE`
  line 10: `return x` -> `return None`
```

80% coverage, yet zero mutants killed: the tests execute the code but assert nothing.
The same module with a proper suite scores 100% coverage and an 86% mutation score.

## Scoring

- **analyze:** 40% static score (lint density, complexity) + 60% Claude review
- **evaluate:** 30% coverage + 40% mutation score + 30% Claude review (weights rebalance when a component is off; failing tests score 0)

## Development

```bash
uv sync
uv run ruff check src tests && uv run mypy && uv run pytest
```

33 tests (LLM calls are faked, no API key needed), 87% line coverage, CI on Python 3.12 and 3.13.

## Türkçe özet

LLM-TestQuality; Claude ile kod kalitesini analiz eden, birim testi üreten ve üretilen testleri
çalıştırıp hata ve kapsam geri bildirimiyle iyileştiren bir komut satırı aracıdır. `tq evaluate`
komutu mutasyon testiyle test paketinin gerçekten hata yakalayıp yakalamadığını ölçer.

## License

MIT
