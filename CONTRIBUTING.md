# Contributing Guide

Thank you for your interest in contributing to `tlate`!

## Core Principles
1. **Original content only:** do not copy text or code from other repositories. Record borrowed workflow ideas in [docs/credits.md](docs/credits.md).
2. **No copyrighted files:** all fixtures in `tests/fixtures/` must be self-authored or clearly under a permissive license. Never commit copyrighted source documents or translation outputs.
3. **Never weaken safety invariants:** no overwriting files, SHA-256 verification, refusal of encrypted/DRM inputs, and zero DRM-removal code.
4. **Language:** documentation, code, identifiers, and technical comments are written in clear international English.

## Setting Up a Local Environment

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
# Optional for PDF testing: pip install -e ".[pdf]"
```

## Checks Before Opening a Pull Request

```bash
ruff check src tests scripts evals
python -m pytest -q
python scripts/validate_skill.py
python scripts/check_markdown_links.py
python scripts/check_licenses.py
```

If you add or update claims in `README.md`, map their evidence in [docs/claims.md](docs/claims.md).
If you add or update dependencies, update [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
Use [Conventional Commits](https://www.conventionalcommits.org/) formatting for commit messages.
