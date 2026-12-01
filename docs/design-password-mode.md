# Design Document: Future Opt-In Password Mode (Not Implemented)

> [!NOTE]
> This document specifies a security architecture for a **possible future** opt-in password mode. **It is NOT implemented in `tlate` `0.1.0`.** Currently, `tlate` refuses all `encrypted_open` files with exit code `4`.

## 1. Goals and Non-Goals

- **Goal:** Allow an authorized user who already possesses a valid open password to translate a password-protected PDF or Office OOXML file without leaking the secret or producing unexpected unencrypted artifacts.
- **Non-Goals:**
  - Never implement password cracking, dictionary/brute-force attacks, or key recovery.
  - Never bypass DRM (`META-INF/rights.xml`, non-obfuscation `META-INF/encryption.xml`, RMS/IRM licensing servers).
  - Never forge or re-apply digital signatures.

## 2. Threat Model

| Threat | Mitigation |
|---|---|
| Password leaked in shell history or `ps` / `Get-Process` | **Forbid** `--password <value>` CLI flags. Accept secrets only via interactive TTY prompt (`getpass.getpass`) or a designated environment variable / file descriptor (`--password-env` / `--password-fd`). |
| Password leaked in logs, exceptions, `MANIFEST.json`, `provenance.json`, or checkpoints | Redact all secret variables from exception formatting; never pass password strings into `logging`, JSONL checkpoints, `segments.meta.json`, or reports. |
| Plaintext unencrypted copy left in OS `/tmp` or `%TEMP%` | Decrypt strictly into an in-memory `io.BytesIO` buffer (`bytearray` zeroed in `finally` where feasible); **never** write decrypted plaintext copies to temporary files on disk. |
| User assumes translated output stays encrypted | Require explicit confirmation (`--confirm-unencrypted-output` or interactive prompt) stating that the translated output file will be written **unencrypted** (unless the user re-protects it afterward with the official app). |
| Untrusted input zip bomb / oversized PDF | Run `check_file_size`, `check_zip_safety`, and `check_page_count` **before** or immediately on container open inside bounded memory limits. |

## 3. Password Acquisition Design

1. No `--password <str>` argument in `argparse`.
2. Allowed input channels (mutually exclusive, opted in via `--password-prompt` or `--password-fd <N>` or `--password-env <VAR>`):
   - Interactive TTY: `getpass.getpass("Document password: ")` (fails with exit `2` if stdin is not a TTY).
   - File descriptor / pipe: read one line from fd `<N>`, strip trailing `\r\n`, immediately clear reference after opening.
   - Named environment variable (`TLATE_DOC_PASSWORD` or `--password-env VAR`): read once and optionally pop from `os.environ` in child subprocesses.
3. On authentication failure, exit with `EncryptedInputError` (`exit 4`) without retrying in a loop (no brute-force loop).

## 4. In-Memory Decryption & Lifecycle

1. Open the encrypted container into an in-memory `BytesIO` stream only.
2. Check for `drm` or `signed` protections on the opened container and apply the standard policy matrix (`drm` still refused unconditionally; `signed` requires `--allow-signed` and neutralizes signatures).
3. Extract segments to `work/segments.jsonl` (only after explicit user consent, noting that extracted `segments.jsonl` contains document text in plaintext).
4. Zero/discard in-memory byte buffers and password references as soon as extraction/rendering completes.
5. Before `apply` writes `output/<name>_<LANG>.<ext>`, require explicit acknowledgment that the translated output is **unencrypted**.

## 5. Candidate Library License Check

Any library added in a future optional extra (never core `dependencies = []`) must pass `scripts/check_licenses.py` (no undocumented/disallowed copyleft in core or default installs):

- **Office OOXML (`msoffcrypto-tool`):** MIT license, pure Python (with `cryptography`, Apache-2.0 / BSD-3-Clause), supports in-memory `BytesIO` decryption of ECMA-376 Agile/Standard encrypted OOXML. Compatible with `tlate`'s MIT license.
- **PDF (`pikepdf` or `pypdf`):**
  - `pikepdf`: MPL-2.0 (weak file-level copyleft; compatible as an optional extra, requires C++/QPDF wheels across Python 3.12–3.15).
  - `pypdf`: BSD-3-Clause, pure Python (with `cryptography` for AES), compatible with MIT.
  - `pymupdf` (existing optional `[pdf]` extra): AGPL-3.0 / Artifex commercial — already restricted to optional `[pdf]`.

## 6. Test Plan (For Future Implementation)

- Unit test verifying CLI rejects `--password` argument (exit `2`) and never records passwords in `MANIFEST.json`, `provenance.json`, `segments.meta.json`, or `--log-file`.
- Unit test using `tempfile` spy / `monkeypatch` proving zero temporary plaintext files are created during in-memory open.
- Integration test for wrong password -> single refusal (`exit 4`), no retry loop.
- Integration test for missing unencrypted-output confirmation -> refused (`exit 4`), no output file written.
- Integration test verifying `drm` inside an unlocked container is still unconditionally refused (`exit 4`).
- `scripts/check_licenses.py` verification on any new optional dependency.
