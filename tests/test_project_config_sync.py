"""Tests for Phase P8: tlate.toml config, key-aware filtering, project mode, and patch sync."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from helpers import cli

from tlate.config import find_config, load_config
from tlate.errors import ExitCode, InputError, UsageError
from tlate.formats.jsonfmt import JsonHandler
from tlate.formats.yamlfmt import YamlHandler
from tlate.pipeline import extract_to
from tlate.segments import read_meta, read_segments
from tlate.skip_rules import classify_skip_reason


def test_tlate_toml_presets_filters_constraints_and_errors(tmp_path):
    proj = tmp_path / "game"
    sub = proj / "data"
    sub.mkdir(parents=True)
    (proj / "glossary.md").write_text(
        "## Glossary\n| EN | JA |\n|---|---|\n| Potion | ポーション |\n",
        encoding="utf-8",
    )
    (proj / "voice-bible.md").write_text("## Style & Register\n- Tone: Crisp fantasy\n", encoding="utf-8")

    cfg_file = proj / "tlate.toml"
    cfg_file.write_text(
        'profile = "rpgmaker"\n'
        'encoding = "shift_jis"\n'
        'glossary = "glossary.md"\n'
        'voice_bible = "voice-bible.md"\n'
        'include_keys = ["ui.*", "dialogue.*", "hero.line", "hero.code"]\n'
        'exclude_keys = ["ui.debug_note"]\n'
        'protect_patterns = ["<<[^>]+>>"]\n'
        "[constraints]\n"
        "max_chars = 64\n"
        "max_lines = 2\n"
        "max_bytes = 180\n"
        "[profiles.custom_ui]\n"
        'exclude_keys = ["*.internal"]\n'
        "[formats.csv]\n"
        'source_column = "en"\n',
        encoding="utf-8",
    )

    assert find_config(sub) == cfg_file.resolve()
    cfg = load_config(start=sub)
    assert cfg.profile == "rpgmaker"
    assert cfg.encoding == "shift_jis"
    assert cfg.max_chars == 64 and cfg.max_lines == 2 and cfg.max_bytes == 180
    assert cfg.resolve_path(cfg.glossary) == (proj / "glossary.md").resolve()
    assert cfg.resolve_path(cfg.voice_bible) == (proj / "voice-bible.md").resolve()
    assert cfg.format_options["csv"]["source_column"] == "en"

    # rpgmaker preset + explicit include/exclude
    assert cfg.key_allowed("ui.title") is True
    assert cfg.key_allowed("ui.debug_note") is False
    assert cfg.key_allowed("map.bgm") is False
    assert cfg.key_allowed("map.characterName") is False
    assert cfg.key_allowed("other.secret") is False  # not in include_keys

    # Custom profile override
    cfg_custom = load_config(cfg_file, profile="custom_ui")
    assert cfg_custom.key_allowed("ui.internal") is False

    # Custom protect_patterns roundtrip via JSON extraction + apply
    src_json = sub / "dialog.json"
    src_json.write_text(
        json.dumps(
            {
                "ui": {
                    "title": "Press <<KEY_A>> and \\C[1]Hero\\C[0]!",
                    "debug_note": "Do not translate this internal note.",
                },
                "hero": {"line": "Hello <<PLAYER>>!"},
                "other": {"secret": "Hidden outside include_keys"},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    seg_path = tmp_path / "segs.jsonl"
    segs, meta = extract_to(src_json, seg_path, target_lang="ja", config=cfg)
    assert meta["profile"] == "rpgmaker"
    by_key = {s.loc["key"]: s for s in segs}
    assert by_key["ui.title"].status == "pending"
    assert "<<KEY_A>>" in by_key["ui.title"].protect.values()
    assert "\\C[1]" in by_key["ui.title"].protect.values()
    assert "\\C[0]" in by_key["ui.title"].protect.values()
    assert by_key["ui.title"].style["max_chars"] == 64
    assert by_key["ui.title"].style["max_lines"] == 2
    assert by_key["ui.title"].style["max_bytes"] == 180
    assert by_key["ui.debug_note"].status == "skip"
    assert by_key["ui.debug_note"].skip_reason == "excluded_by_config"
    assert by_key["other.secret"].status == "skip"
    assert by_key["other.secret"].skip_reason == "excluded_by_config"

    # Direct JsonHandler & YamlHandler key filtering
    j_segs = JsonHandler().extract(src_json, config=cfg)
    assert any(s.loc["key"] == "ui.debug_note" and s.skip_reason == "excluded_by_config" for s in j_segs)
    yml_file = sub / "strings.yaml"
    yml_file.write_text("ui:\n  title: Play\n  debug_note: Skip this\n", encoding="utf-8")
    y_segs = YamlHandler().extract(yml_file, config=cfg)
    assert any(s.loc["key"] == "ui.debug_note" and s.skip_reason == "excluded_by_config" for s in y_segs)

    # Error handling: missing config, invalid regex, unknown profile
    with pytest.raises(InputError):
        load_config(tmp_path / "missing.toml")
    bad_regex_cfg = tmp_path / "bad.toml"
    bad_regex_cfg.write_text('protect_patterns = ["[unclosed"]\n', encoding="utf-8")
    with pytest.raises(UsageError):
        load_config(bad_regex_cfg)
    r_bad_prof = cli("inspect", src_json, "--to", "ja", "--config", cfg_file, "--profile", "nope")
    assert r_bad_prof.returncode == ExitCode.USAGE


def test_key_aware_skip_heuristics():
    assert classify_skip_reason("Knight Portrait", key="npc.characterName") == "non_translatable_key"
    assert classify_skip_reason("hero_walk.png", key="npc.characterName") == "code_or_identifier"
    assert classify_skip_reason("Battle Theme 01", key="map.bgm") == "non_translatable_key"
    assert classify_skip_reason("#ff00aa", key="theme.hex_color") == "non_translatable_key"
    assert classify_skip_reason("usr-991", key="account.user_id") == "non_translatable_key"
    assert classify_skip_reason("assets/ui/panel.png", key="panel.asset_path") == "non_translatable_key"
    # Real multi-word sentence under a generic/sentence-bearing key is NOT skipped
    assert classify_skip_reason("Enter your hero name below.", key="hero.prompt") is None
    assert classify_skip_reason("The main town theme plays softly here.", key="map.bgm") is None


def test_project_multifile_mode_end_to_end_and_refusal(tmp_path):
    proj = tmp_path / "my_project"
    (proj / "ui").mkdir(parents=True)
    (proj / "docs").mkdir(parents=True)
    (proj / "dialogue").mkdir(parents=True)
    (proj / "assets").mkdir(parents=True)

    (proj / "tlate.toml").write_text(
        'profile = "web"\n'
        'exclude_files = ["docs/draft.md"]\n'
        'glossary = "glossary.md"\n'
        'voice_bible = "voice-bible.md"\n',
        encoding="utf-8",
    )
    (proj / "glossary.md").write_text(
        "## Glossary\n| EN | ID |\n|---|---|\n| Save Game | Simpan Permainan |\n",
        encoding="utf-8",
    )
    (proj / "voice-bible.md").write_text(
        "## Style & Register\n- Tone: Friendly adventure\n",
        encoding="utf-8",
    )
    (proj / "ui" / "menu.json").write_text(
        json.dumps(
            {
                "id": "menu_main",
                "title": "Main Menu",
                "action": "Save Game",
                "url": "https://example.com/save",
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (proj / "docs" / "guide.md").write_text(
        "# Welcome\n\nPress **Save Game** anytime.\n\nMain Menu\n",
        encoding="utf-8",
    )
    (proj / "docs" / "draft.md").write_text("Ignored draft file.\n", encoding="utf-8")
    (proj / "dialogue" / "scene.yaml").write_text(
        "intro: Press **Save Game** anytime.\n"
        "menu: Main Menu\n"
        "bye: See you soon!\n",
        encoding="utf-8",
    )
    (proj / "assets" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    # 1. Init + Inspect
    r_init = cli("init", proj, "--from", "en", "--to", "id", "--out-root", tmp_path / "out")
    assert r_init.returncode == 0, r_init.stderr
    res_dir = Path(r_init.stdout.strip())
    manifest = json.loads((res_dir / "MANIFEST.json").read_text(encoding="utf-8"))
    assert manifest["mode"] == "project"
    assert manifest["file_count"] == 3
    rels = [f["rel_path"] for f in manifest["files"]]
    assert rels == ["dialogue/scene.yaml", "docs/guide.md", "ui/menu.json"]

    r_insp = cli("inspect", proj, "--to", "id")
    assert r_insp.returncode == 0, r_insp.stderr
    insp = json.loads(r_insp.stdout)
    assert insp["mode"] == "project" and insp["file_count"] == 3
    assert any(s["rel_path"] == "docs/draft.md" and s["reason"] == "excluded_by_config" for s in insp["skipped_files"])

    # 2. Extract unified segments.jsonl
    r_ext = cli("extract", proj, "--result", res_dir)
    assert r_ext.returncode == 0, r_ext.stderr
    ext = json.loads(r_ext.stdout)
    assert ext["mode"] == "project" and ext["file_count"] == 3
    seg_path = res_dir / "work" / "segments.jsonl"
    segs = read_segments(seg_path)
    meta = read_meta(seg_path)
    assert meta["mode"] == "project"
    assert any(s.id.startswith("f0001:") for s in segs)
    assert any(s.loc.get("file") == "ui/menu.json" and s.loc.get("key") == "id" and s.status == "skip" for s in segs)

    # 3. Batch (cross-file deduplication + config glossary/voice-bible auto-resolved)
    r_batch = cli("batch", seg_path, "--max-tokens", "500")
    assert r_batch.returncode == 0, r_batch.stderr
    b_info = json.loads(r_batch.stdout)
    assert b_info["duplicates_skipped"] >= 2  # "Main Menu" & "Press **Save Game** anytime." duplicated across files
    assert Path(b_info["voice_bible_file"]) == (proj / "voice-bible.md").resolve()

    # Translate batched segments
    bdir = Path(b_info["batch_dir"])
    idx = json.loads((bdir / "index.json").read_text(encoding="utf-8"))
    tr_map = {
        "Press **Save Game** anytime.": "Tekan **Simpan Permainan** kapan saja.",
        "Press ⟦S1⟧Save Game⟦/S1⟧ anytime.": "Tekan ⟦S1⟧Simpan Permainan⟦/S1⟧ kapan saja.",
        "See you soon!": "Sampai jumpa lagi!",
        "Welcome": "Selamat Datang",
        "Main Menu": "Menu Utama",
        "Save Game": "Simpan Permainan",
    }
    tr_file = Path(idx["files"][0]["translations_file"])
    tr_file.parent.mkdir(parents=True, exist_ok=True)
    b_items = [json.loads(ln) for ln in (bdir / idx["files"][0]["file"]).read_text(encoding="utf-8").splitlines()]
    tr_file.write_text(
        "\n".join(
            json.dumps({"id": item["id"], "text": tr_map[item["text"]]}, ensure_ascii=False)
            for item in b_items
        )
        + "\n",
        encoding="utf-8",
    )

    # 4. Apply mirrored output tree (never overwriting on second run)
    r_app = cli("apply", "--result", res_dir)
    assert r_app.returncode == 0, r_app.stderr
    app_info = json.loads(r_app.stdout)
    assert app_info["mode"] == "project" and app_info["files_written"] == 3
    assert app_info["propagated_from_duplicates"] >= 2
    out_dir = Path(app_info["output_dir"])
    menu_out = json.loads((out_dir / "ui" / "menu.json").read_text(encoding="utf-8"))
    assert menu_out["id"] == "menu_main"  # excluded/skipped key untouched
    assert menu_out["title"] == "Menu Utama"
    assert menu_out["action"] == "Simpan Permainan"
    guide_out = (out_dir / "docs" / "guide.md").read_text(encoding="utf-8")
    assert "Tekan **Simpan Permainan** kapan saja." in guide_out and "Menu Utama" in guide_out
    scene_out = (out_dir / "dialogue" / "scene.yaml").read_text(encoding="utf-8")
    assert "Simpan Permainan" in scene_out

    # Second apply must write to run-2 without overwriting first output
    r_app2 = cli("apply", "--result", res_dir)
    assert r_app2.returncode == 0, r_app2.stderr
    assert Path(json.loads(r_app2.stdout)["output_dir"]).name == "run-2"

    # 5. Project QA (clean pass + cross-file inconsistent duplicate check)
    r_qa = cli("qa", "--result", res_dir, "--json")
    assert r_qa.returncode == 0, r_qa.stderr
    qa_json = json.loads(r_qa.stdout)
    assert qa_json["errors"] == []
    assert any("consistent translations" in n for n in qa_json["notes"])

    # Inconsistent duplicate translation across files triggers warning
    bad_tr = res_dir / "work" / "bad_tr.jsonl"
    dup_segs = [s for s in segs if s.text == "Main Menu"]
    assert len(dup_segs) == 3
    bad_tr.write_text(
        json.dumps({"id": dup_segs[0].id, "text": "Menu Utama"}) + "\n"
        + json.dumps({"id": dup_segs[1].id, "text": "Daftar Menu"}) + "\n",
        encoding="utf-8",
    )
    r_qa_bad = cli("qa", "--result", res_dir, "--translations", bad_tr, "--json")
    assert any("Inconsistent duplicate translations" in w for w in json.loads(r_qa_bad.stdout)["warnings"])

    # 6. Verify succeeds, then fails if a source file is mutated
    r_ver = cli("verify", res_dir)
    assert r_ver.returncode == 0, r_ver.stderr
    (proj / "ui" / "menu.json").write_text('{"title": "Tampered"}\n', encoding="utf-8")
    r_ver_fail = cli("verify", res_dir)
    assert r_ver_fail.returncode == ExitCode.FAILED

    # 7. Encrypted file inside project dir causes init to refuse upfront (exit 4)
    enc_proj = tmp_path / "enc_proj"
    enc_proj.mkdir()
    (enc_proj / "ok.txt").write_text("Hello\n", encoding="utf-8")
    enc_zip = enc_proj / "locked.docx"
    with zipfile.ZipFile(enc_zip, "w") as zf:
        zf.writestr("word/document.xml", "<w:document/>")
    raw_bytes = bytearray(enc_zip.read_bytes())
    # Set general purpose bit 0 (encrypted) in local file header and central directory
    idx_pk34 = raw_bytes.find(b"PK\x03\x04")
    raw_bytes[idx_pk34 + 6] |= 0x01
    idx_pk12 = raw_bytes.find(b"PK\x01\x02")
    raw_bytes[idx_pk12 + 8] |= 0x01
    enc_zip.write_bytes(bytes(raw_bytes))
    out_enc = tmp_path / "enc_out"
    r_enc = cli("init", enc_proj, "--to", "id", "--out-root", out_enc)
    assert r_enc.returncode == ExitCode.SAFETY
    assert not out_enc.exists()


def test_incremental_patch_sync_two_way_three_way_and_project(tmp_path):
    # 1. 2-way sync via `tlate extract --existing-target` on JSON
    v2_json = tmp_path / "v2.json"
    v2_json.write_text(
        json.dumps(
            {
                "hello": "Hello {name}!",
                "changed_tok": "Score {score} on {level}",
                "new_msg": "Brand new feature unlocked.",
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    existing_id = tmp_path / "existing_id.json"
    existing_id.write_text(
        json.dumps(
            {
                "hello": "Halo {name}!",
                "changed_tok": "Skor {score}",  # missing {level} -> must NOT be seeded!
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    r_init = cli("init", v2_json, "--from", "en", "--to", "id", "--out-root", tmp_path / "sync_out")
    assert r_init.returncode == 0, r_init.stderr
    res_dir = Path(r_init.stdout.strip())
    r_ext = cli("extract", v2_json, "--result", res_dir, "--existing-target", existing_id)
    assert r_ext.returncode == 0, r_ext.stderr
    ext_info = json.loads(r_ext.stdout)
    sync_info = ext_info["sync"]
    assert sync_info["seeded_unchanged"] == 1
    assert sync_info["token_mismatch_skipped"] == 1
    assert sync_info["new_or_modified_pending"] == 2
    assert Path(sync_info["sync_translations_file"]).is_file()

    # Subsequent batch skips the seeded segment and only sends the 2 remaining pending ones
    r_batch = cli("batch", res_dir / "work" / "segments.jsonl")
    assert r_batch.returncode == 0, r_batch.stderr
    b_info = json.loads(r_batch.stdout)
    assert b_info["already_translated"] == 1
    assert b_info["segments_in_batches"] == 2

    # 2. 3-way sync with --previous-source (catches edited source text on same key + moved text)
    prev_md = tmp_path / "v1.md"
    prev_md.write_text(
        "# Welcome\n\n"
        "Old paragraph wording.\n\n"
        "Moved paragraph stays identical.\n",
        encoding="utf-8",
    )
    prev_tgt = tmp_path / "v1_id.md"
    prev_tgt.write_text(
        "# Selamat Datang\n\n"
        "Kalimat paragraf lama.\n\n"
        "Paragraf pindahan tetap sama.\n",
        encoding="utf-8",
    )
    cur_md = tmp_path / "v2.md"
    cur_md.write_text(
        "# Welcome\n\n"
        "Updated paragraph wording now.\n\n"
        "Brand new closing note.\n\n"
        "Moved paragraph stays identical.\n",
        encoding="utf-8",
    )
    r_sync_md = cli(
        "sync",
        cur_md,
        "--existing-target",
        prev_tgt,
        "--previous-source",
        prev_md,
        "--out",
        tmp_path / "md_v2.jsonl",
        "--from",
        "en",
        "--to",
        "id",
    )
    assert r_sync_md.returncode == 0, r_sync_md.stderr
    smd = json.loads(r_sync_md.stdout)
    # "Welcome" unchanged + "Moved paragraph stays identical." recovered = 2 seeded; updated + new = 2 pending
    assert smd["seeded_unchanged"] == 2
    assert smd["new_or_modified_pending"] == 2

    # 3. Project directory sync
    p_v1 = tmp_path / "p_v1"
    p_v2 = tmp_path / "p_v2"
    p_id = tmp_path / "p_id"
    for d in (p_v1, p_v2, p_id):
        (d / "ui").mkdir(parents=True)
    (p_v1 / "ui" / "app.json").write_text(json.dumps({"ok": "OK", "title": "Old Title"}), encoding="utf-8")
    (p_id / "ui" / "app.json").write_text(json.dumps({"ok": "Oke", "title": "Judul Lama"}), encoding="utf-8")
    (p_v2 / "ui" / "app.json").write_text(
        json.dumps({"ok": "OK", "title": "New Title", "quit": "Exit"}),
        encoding="utf-8",
    )

    r_pinit = cli("init", p_v2, "--from", "en", "--to", "id", "--out-root", tmp_path / "p_res")
    pres_dir = Path(r_pinit.stdout.strip())
    r_psync = cli(
        "sync",
        p_v2,
        "--result",
        pres_dir,
        "--existing-target",
        p_id,
        "--previous-source",
        p_v1,
    )
    assert r_psync.returncode == 0, r_psync.stderr
    ps = json.loads(r_psync.stdout)
    assert ps["mode"] == "project"
    assert ps["seeded_unchanged"] == 1
    assert ps["new_or_modified_pending"] == 2
