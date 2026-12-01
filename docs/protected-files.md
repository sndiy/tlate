# Protected, Restricted, and Signed Files

`tlate` enforces a single shared protection detector (`detect_protection`) and policy matrix (`enforce_protection_policy`) across `init`, `inspect`, `extract`, `ocr`, `apply`, and `compare`. Detection uses pure Python stdlib (`zipfile`, `xml.etree.ElementTree`, and raw byte scans) so protections are caught **even when optional extras (`[pdf]`, `[office]`, `[ocr]`) are not installed**.

`tlate` never includes password-cracking, brute-force, key-recovery, decryption, or DRM-removal code.

## Policy Matrix

| Kind | Examples detected | `inspect` / `compare` | `init` / `extract` / `ocr` | `apply` |
|---|---|---|---|---|
| `encrypted_open` | PDF `/Encrypt` (user-password or unverified without `[pdf]`), Office `OLE_MAGIC` (`\xd0\xcf\x11\xe0...`) / RMS/IRM containers, encrypted ZIP entries (`ZipInfo.flag_bits & 0x1`) | Refused (`exit 4`) | Refused (`exit 4`); no result folder created | Refused (`exit 4`); no output written |
| `drm` | EPUB `META-INF/rights.xml`; `META-INF/encryption.xml` using any algorithm other than IDPF/Adobe font obfuscation | Refused (`exit 4`) | Refused (`exit 4`); **no override flag** | Refused (`exit 4`); **no override flag** |
| `edit_restricted` | OOXML `w:documentProtection`, `w:writeProtection`, `w:readOnlyRecommended`, `sheetProtection`, `workbookProtection`, `fileSharing`, `p:modifyVerifier`; openable PDF with `/Encrypt` permission limits | Reported in JSON and stderr | Refused (`exit 4`) unless `--allow-edit-restricted` is passed | OOXML: requires `--allow-edit-restricted`; copies protection elements unchanged. PDF: **refused (`exit 4`)** because rewriting would alter/strip `/Encrypt` |
| `signed` | PDF `/Type /Sig`, `/FT /Sig`, `/ByteRange`, `/DocMDP`, `/UR3`, signature widgets; OOXML `_xmlsignatures/*` & `digital-signature` rels; EPUB `META-INF/signatures.xml` | Reported in JSON and stderr | Refused (`exit 4`) unless `--allow-signed` is passed | Requires `--allow-signed`; **removes/neutralizes signature parts in output**, verifies clean reopen, and writes `provenance.json` |
| `macros_or_active` | OOXML `vbaProject.bin`, `activeX/*`, macro-enabled content types; PDF `/JavaScript`, `/JS`, `/Launch`, JS/Launch `/OpenAction` | Reported only (never executed) | Reported only (never executed) | Reported only (never executed) |

### Exact `encrypted_open` Message

When `encrypted_open` is detected, `tlate` exits with code `4` (`EncryptedInputError`) and prints:

> `File is password-protected. Open it with the official app using your own password, save an unprotected copy, and run tlate on that copy.`

### EPUB Font Obfuscation

Per the EPUB specification, font obfuscation in `META-INF/encryption.xml` using `http://www.idpf.org/2008/embedding` or `http://ns.adobe.com/pdf/enc#RC` is **not** DRM and is allowed. Any other algorithm or missing algorithm declaration is refused as `drm`.

### Signature Neutralization & Provenance (`--allow-signed`)

When a signed source document is translated with `--allow-signed`:

- **OOXML (`.docx`, `.pptx`, `.xlsx`):** removes `_xmlsignatures/*` entries, removes `digital-signature` relationships from `.rels`, and removes signature `<Override>` / `.sigs` `<Default>` entries from `[Content_Types].xml`.
- **EPUB (`.epub`):** removes `META-INF/signatures.xml`.
- **PDF (`.pdf`):** removes signature widgets (`PDF_WIDGET_TYPE_SIGNATURE`), catalog `/Perms`, `/AcroForm/SigFlags`, and detached `/Type /Sig` / `/ByteRange` objects.
- **Verification:** `tlate` re-opens the rendered output bytes in memory to confirm valid ZIP/XML or PDF structure with no remaining signature objects.
- **Provenance:** writes `<result>/reports/provenance.json` (or `<output>.provenance.json` / `--provenance <path>` in standalone `apply`) containing `source_sha256`, `output_sha256`, `detections`, `tool_version`, `utc_time`, `language_pair`, `acknowledged_flags`, `signature_neutralized: true`, and `"note": "unsigned derivative translation; not certified"`.

### Legal / Official Document Notice

`detect_legal_content` inspects text and document headings for legal/official markers (`contract`, `agreement`, `affidavit`, `notary`, `power of attorney`, `certificate`, `sworn`, `court`, `subpoena`, `deed`, etc.). When detected, CLI output and `reports/QA_report.md` emit a disclaimer stating that the output is **not a certified/sworn translation**.

## What Is Detected vs. What Is Not Handled

### Detected
- Password-protected PDFs (`/Encrypt` raw scan and `pymupdf` `needs_pass`), OLE-encrypted Office containers (`OLE_MAGIC`), RMS/IRM stream/entry names, and ZIP entries with `flag_bits & 0x1`.
- EPUB `META-INF/rights.xml` and non-font-obfuscation `META-INF/encryption.xml`.
- OOXML edit/write/read-only XML elements (`w:documentProtection`, `w:writeProtection`, `w:readOnlyRecommended`, `sheetProtection`, `workbookProtection`, `fileSharing`, `p:modifyVerifier`) parsed with stdlib `xml.etree.ElementTree` (after rejecting `DOCTYPE`/`ENTITY`).
- Openable PDF permission restrictions (`doc.permissions` / `/Encrypt` `/P`).
- Digital signatures in PDF (`/Sig`, `/ByteRange`, `/DocMDP`, `/UR3`, signature widgets), OOXML (`_xmlsignatures/`, `digital-signature` rels), and EPUB (`META-INF/signatures.xml`).
- Active content / macros in OOXML (`vbaProject.bin`, `activeX/`, macro-enabled content types) and PDF (`/JavaScript`, `/JS`, `/Launch`, JS/Launch `/OpenAction`).
- Resource-limit & archive-safety hazards (`check_file_size`, `check_zip_safety` path traversal & zip bombs, `check_image_pixels` decompression bombs, `check_page_count`, `check_segment_count`).

### Not Handled (Out of Scope)
- **Password entry or decryption:** `tlate` does not prompt for passwords or decrypt protected files (see [design-password-mode.md](design-password-mode.md) for a future opt-in design only).
- **DRM removal or circumvention:** never implemented and never overridden.
- **Applying edits to edit-restricted PDFs:** refused (`exit 4`) because PDF rewriting alters/strips `/Encrypt`.
- **Re-signing or certifying outputs:** `tlate` never copies, forges, or applies digital signatures, and never produces legally certified/sworn translations.
- **Translating or executing macros / ActiveX / JavaScript / PDF form widget values:** reported only; never executed and never automatically translated.
- **Encrypted/compressed PDF `/ObjStm` markers when `[pdf]` and `[ocr]` are absent:** pure-stdlib mode flags uncompressed `/Encrypt` safely, while inspecting compressed object streams without `/Encrypt` at the top level requires `[pdf]` (`pymupdf`).
- **Custom/non-standard archive encryption outside ZIP `flag_bits & 0x1`, OLE, and EPUB `encryption.xml`:** proprietary third-party wrappers are out of scope.
