# LLM-TestQuality

[![CI](https://github.com/cemserdar/LLM-TestQuality/actions/workflows/ci.yml/badge.svg)](https://github.com/cemserdar/LLM-TestQuality/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13-blue)
![Coverage](https://img.shields.io/badge/branch%20coverage-99.9%25-brightgreen)
![Mutation](https://img.shields.io/badge/mutation%20score-%E2%89%A580%25%20per%20module-brightgreen)
![Tests](https://img.shields.io/badge/tests-224-blue)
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
- CI-ready: `--min-score` / `--min-mutation` exit codes, JSON and Markdown reports for PR comments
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
Hypothesis · mypy `--strict` · GitHub Actions

## Quickstart

```bash
uv tool install git+https://github.com/cemserdar/LLM-TestQuality
ant auth login                # or: export ANTHROPIC_API_KEY=...

tq analyze src/
tq generate src/pkg/module.py --coverage 95
tq evaluate src/pkg/module.py -t tests/test_module.py --mutants 50
```

## Use it in VS Code without an API key (MCP)

LLM-TestQuality also ships an **MCP server** (`tq-mcp`). The server does the measuring
(ruff, complexity, pytest + coverage, mutation testing); the model you already use in your
editor (GitHub Copilot agent mode, Claude Code, Cursor) does the reviewing and test writing.
No `ANTHROPIC_API_KEY` needed.

The repo includes [`.vscode/mcp.json`](.vscode/mcp.json). For your own project, add the same file:

```json
{
  "servers": {
    "llm-testquality": {
      "type": "stdio",
      "command": "uvx",
      "args": ["--from", "git+https://github.com/cemserdar/LLM-TestQuality", "tq-mcp"],
      "cwd": "${workspaceFolder}"
    }
  }
}
```

Then open Copilot Chat in **Agent** mode and ask, e.g. *"write tests for src/pkg/module.py and
raise the mutation score"*, or run the `/mcp.llm-testquality.generate_tests` prompt.
Claude Code: `claude mcp add llm-testquality -- uvx --from git+https://github.com/cemserdar/LLM-TestQuality tq-mcp`.

| MCP tool / prompt | What it does |
|---|---|
| `analyze_code` | Lint + complexity + static score, plus a ready-made review prompt for the editor's model |
| `run_tests` | Runs pytest in a subprocess, returns pass/fail, coverage % and uncovered lines |
| `evaluate_tests` | Coverage + parallel mutation testing, returns surviving mutants to kill |
| `generate_tests` (prompt) | Write tests → `run_tests` → fix until the coverage target → `evaluate_tests` |
| `review_code` (prompt) | Code review using the same rubric and scoring as `tq analyze` |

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

## Quality of this project's own tests

The tool is held to the bar it sets for others. CI runs `tq evaluate` on **its own source code**
(dogfooding) and fails if any module's mutation score drops below 80%.

| Gate (enforced in CI) | Result |
|---|---|
| Tests | 224 (unit, integration, CLI end-to-end, Hypothesis property-based, regression) |
| Line + branch coverage | 99.9% (gate: ≥ 95%) |
| Mutation score per module | 84.8-100% (gate: ≥ 80%) |
| Static checks | ruff, ruff format, mypy `--strict` |

| Module | Mutation score |
|---|---:|
| `llm.py` (Claude client) | 100% |
| `config.py` | 100% |
| `mcp_server.py` (VS Code / MCP) | 100% |
| `analyzer.py` | 96.9% |
| `generator.py` (test generation loop) | 96.8% |
| `report.py` | 95.6% |
| `mutation.py` (mutation engine) | 95.2% |
| `runner.py` (pytest + coverage runner) | 92.3% |
| `static.py` | 92.0% |
| `evaluator.py` | 86.2% |
| `cli.py` | 84.8% |

Numbers are from the CI run (every candidate mutant, no sampling); each module also has 100% line coverage
from its own tests. Remaining survivors are equivalent mutants (e.g. `capture_output=True, text=True` → bytes, which
`json.loads` also accepts) or cosmetic defaults. Property-based tests check, over thousands of random
programs, that every generated mutant is valid Python, differs from the original, and preserves docstrings.

## Development

```bash
uv sync
uv run ruff check src tests && uv run mypy
uv run pytest --cov=testquality --cov-branch --cov-fail-under=95
uv run tq evaluate src/testquality/static.py -t tests/test_static.py -t tests/test_static_detail.py \
  --no-llm --mutants 500 --min-mutation 80
```

All LLM calls are faked in tests, so no API key is needed. CI runs on Python 3.12 and 3.13.

## Türkçe özet

LLM-TestQuality; Claude ile kod kalitesini analiz eden, birim testi üreten ve üretilen testleri
çalıştırıp hata ve kapsam geri bildirimiyle iyileştiren bir komut satırı aracıdır. `tq evaluate`
komutu mutasyon testiyle test paketinin gerçekten hata yakalayıp yakalamadığını ölçer. Projenin
kendi testleri de bu araçla ölçülür: 224 test, %99.9 dal kapsamı ve her modülde en az %80 mutasyon
skoru CI'da zorunludur.
API anahtarı olmadan VS Code içinde (Copilot agent modu, Claude Code) MCP sunucusu `tq-mcp` ile
kullanılabilir: ölçümü araç yapar, yorumlama ve test yazmayı editörün modeli yapar.

## License

MIT
