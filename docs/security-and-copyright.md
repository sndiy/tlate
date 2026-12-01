# Security, Privacy, Copyright, and Dependency Licenses

## 1. File safety (tested invariants)
- All output writes use exclusive file creation (`open(..., "xb")`): source files and previous
  output files cannot be overwritten.
- `MANIFEST.json` records the source file's SHA-256 hash; `reports/outputs.jsonl` records the SHA-256
  hash of every output. `tlate verify` verifies both.
- A single shared protection detector and policy guard (`src/tlate/protection.py`) runs across
  `init`, `inspect`, `extract`, `ocr`, `apply`, and `compare` — even when optional extras (`[pdf]`,
  `[office]`, `[ocr]`) are not installed:
  - Password-protected / encrypted-open inputs (`encrypted_open`: PDF `/Encrypt`, Office OLE/RMS
    containers, encrypted ZIP entries) and DRM-protected EPUBs (`drm`: `META-INF/rights.xml` or
    non-font-obfuscation `META-INF/encryption.xml`) are refused upfront with exit code `4` before any
    result directory is created.
  - Edit-restricted files (`edit_restricted`) require `--allow-edit-restricted` (OOXML protection
    elements are preserved untouched; `apply` on edit-restricted PDFs is refused because PDF
    rewriting would alter `/Encrypt`).
  - Digitally signed files (`signed`) require `--allow-signed`; `apply` strips/neutralizes
    signatures from the output, verifies the output re-opens cleanly, and records `provenance.json`.
  - Macros and active content (`macros_or_active`) are reported only and never executed.
  - See [protected-files.md](protected-files.md) for the full policy matrix and boundaries, and
    [design-password-mode.md](design-password-mode.md) for the unimplemented future password-mode design.
- Resource limits and safe parsing (`src/tlate/limits.py`, `src/tlate/images.py`) enforce archive
  path-traversal checks, zip-bomb ratio/size/entry caps, image pixel decompression-bomb guards,
  XML `DOCTYPE`/`ENTITY` rejection, and size/page/segment limits.
- The package contains no decryption, password authentication, or DRM-removal code (enforced by
  static tests in `tests/test_safety.py`).

## 2. Privacy, consent, and copyright
- `tlate` runs completely locally and never silently calls external LLM or third-party services.
- Per [skills/tlate/SKILL.md](../skills/tlate/SKILL.md) and [AGENTS.md](../AGENTS.md), agents must
  request explicit user permission before making network requests, downloading OCR models/packages,
  or writing outside the workspace/result folder.
- Use this tool only on documents you have the legal right to process (personal study or authorized
  work).
- Never commit source documents or translated copies of copyrighted works into a git repository;
  `.gitignore` blocks `tlate-output/`, `work/`, `output/`, and common document
  extensions.

## 3. PyMuPDF license notice (required reading)
The default PDF rewriting backend uses **PyMuPDF** as an **optional** dependency
(`pip install 'tlate[pdf]'`) and is **not vendored** in this repository. (The `tlate ocr`
extraction pipeline uses `pypdfium2`, licensed under BSD-3-Clause / Apache-2.0, and runs without
PyMuPDF.)

PyMuPDF is dual-licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0)** or a
**commercial license from Artifex Software**. If you install, distribute, or run the `[pdf]` extra
as a network service, you are solely responsible for evaluating and complying with PyMuPDF's license
obligations. This document is not legal advice.

See the complete list of dependency licenses in [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).
