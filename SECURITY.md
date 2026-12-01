# Security Policy

## Scope and Implemented Controls
- **No-overwrite invariants:** Every output write uses exclusive file creation (`open(..., "xb")`) inside a fresh `tlate-output/<stem>_<LANG>_<timestamp>/` directory. Source files and prior outputs are never overwritten or deleted.
- **Integrity verification:** `MANIFEST.json` records the source file SHA-256 hash and `reports/outputs.jsonl` records output SHA-256 hashes; `tlate verify` checks both.
- **Shared protection detection & policy enforcement (`src/tlate/protection.py`):**
  - Pure-stdlib detection across `init`, `inspect`, `extract`, `ocr`, `apply`, and `compare`, even when optional extras (`[pdf]`, `[office]`, `[ocr]`) are missing.
  - Refuses `encrypted_open` inputs (password-protected PDFs, OLE/RMS Office containers, encrypted ZIP entries) with exit code `4` before creating result directories.
  - Refuses `drm` inputs (EPUB `META-INF/rights.xml` or non-font-obfuscation `META-INF/encryption.xml`) unconditionally with exit code `4`.
  - Enforces `--allow-edit-restricted` for `edit_restricted` inputs (preserving OOXML protection XML untouched; refusing `apply` on edit-restricted PDFs with exit `4`).
  - Enforces `--allow-signed` for `signed` inputs, neutralizes digital signature parts in translated outputs, verifies the cleaned output re-opens, and records `reports/provenance.json`.
  - Reports `macros_or_active` (VBA/ActiveX/PDF JS/Launch) as warnings only; never executes active content.
- **Safe parsing & resource limits:** Rejects XML `DOCTYPE`/`ENTITY` declarations, validates ZIP central directories for path traversal and zip bombs (`check_zip_safety`), checks image pixel limits for decompression bombs (`check_image_pixels`), and enforces size/page/segment limits (`ResourceLimits`).
- **Legal disclaimer detection:** Detects legal/official document markers and emits a `"not a certified/sworn translation"` notice in CLI output and `QA_report.md`.

## Out of Scope / Not Implemented
- **No decryption, password cracking, brute-force, key recovery, or DRM removal:** `tlate` never attempts to unlock protected files or strip permissions. (A future opt-in password mode is design-only in [docs/design-password-mode.md](docs/design-password-mode.md).)
- **No certified or sworn translations:** Outputs are uncertified derivative drafts.
- **No macro or script execution:** Active content is neither executed nor translated.
- See [docs/protected-files.md](docs/protected-files.md) for the full list of detected vs. unhandled protections.

## Reporting a Vulnerability
**Do not open a public issue for security vulnerabilities.**

Report privately through *GitHub Security Advisories* (*Report a vulnerability* under the repository's
**Security** tab) or contact the repository maintainer directly. Please include minimal reproduction
steps (using self-authored fixtures, never copyrighted documents), estimated impact, and your
Python / `tlate` version.

We aim to respond to reports within 7 business days.
