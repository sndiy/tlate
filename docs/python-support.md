# Python Version Support Policy

## 1. Support Policy

`tlate` follows the upstream CPython release lifecycle (`devguide.python.org` / `endoflife.date`):

- **Minimum version bump rule:** The minimum supported Python version in [pyproject.toml](../pyproject.toml)
  (`requires-python`) is bumped whenever a supported Python release reaches **end-of-life (EOL)**.
- **Current target:** `requires-python = ">=3.12"`, matching `[tool.ruff] target-version = "py312"` and
  the CI test matrix across `3.12`, `3.13`, `3.14`, and `3.15` on `ubuntu-latest` and `windows-latest`.
- **No silent Python-version caps:** Optional extras are audited across all supported Python versions
  (`3.12–3.15`) on Windows and Linux without silent `python_version < ...` workarounds.

## 2. Verified Python Release Status (Verified `2026-11-30`)

Sources: `https://devguide.python.org/versions/` and `https://endoflife.date/api/python.json` (checked `2026-11-30`).

| Python | PEP | Status | Release Date | Latest Patch | EOL Date | `tlate` Support |
|---|---|---|---|---|---|---|
| `3.15` | PEP 790 | `bugfix` | `2026-10-09` | `3.15.2` (`2026-10-25`) | `2031-10-31` | Supported (CI tested on Ubuntu & Windows) |
| `3.14` | PEP 745 | `bugfix` | `2025-10-07` | `3.14.10` (`2026-10-25`) | `2030-10-31` | Supported (CI tested on Ubuntu & Windows) |
| `3.13` | PEP 719 | `security` | `2024-10-07` | `3.13.18` (`2026-10-25`) | `2029-10-31` | Supported (CI tested on Ubuntu & Windows) |
| `3.12` | PEP 693 | `security` | `2023-10-02` | `3.12.16` (`2026-10-25`) | `2028-10-31` | Minimum supported (`>=3.12`, CI tested on Ubuntu & Windows) |
| `3.11` | PEP 664 | `security` | `2022-10-24` | `3.11.18` (`2026-10-25`) | `2027-10-31` | Not targeted (`requires-python = ">=3.12"`; ecosystem dependencies such as `numpy 2.5.5` require `>=3.12`) |
| `3.10` | PEP 619 | `end-of-life` | `2021-10-04` | `3.10.22` (`2026-10-01`) | `2026-10-01` | Unsupported (EOL) |

## 3. Extra Compatibility Notes Across `3.12–3.15`

- **Core CLI (`0` dependencies) & `[office]`, `[yaml]`, `[compare]`, `[ocr]`, `[dev]`:** Fully
  supported on Python `3.12–3.15` on Windows and Linux with binary wheels and zero `python_version`
  markers (`[ocr]` uses `pypdfium2>=5.0`, `Pillow>=12.0`, and `tesserocr>=2.13.0`).
- **`[pdf]` (`pymupdf`):** `pymupdf 2.2` declares `onnxruntime` (which lacks `cp315` wheels), so `pip` on
  Python `3.15` automatically resolves `pymupdf 1.28.2` (`cp310-abi3` wheels with zero transitive
  dependencies). See [docs/dependencies.md](dependencies.md).
