"""Tests for Phase P7: Voice Bible, non-Latin/no-space glossary engine, pilot speaker diversity, and setup."""

from __future__ import annotations

import json
from pathlib import Path

from helpers import ROOT, cli

from tlate.glossary import (
    count_term,
    load_voice_bible,
    parse_glossary,
    parse_voice_bible,
    scan_candidates,
)
from tlate.memory import (
    TranslationMemory,
    plan_batches,
    render_stable_prefix,
    select_pilot_segments,
)
from tlate.pipeline import extract_to
from tlate.segments import Segment


def test_parse_voice_bible_separated_combined_and_precedence(tmp_path):
    vb_path = tmp_path / "voice-bible.md"
    vb_path.write_text(
        "# Voice & Style Bible\n\n"
        "<!-- comment ignored -->\n"
        "## Style & Register\n"
        "- **Tone / Audience:** Dark fantasy RPG\n"
        "- **Formality / Address:** Informal among allies; formal toward royalty\n"
        "- Keep combat callouts punchy.\n\n"
        "## Characters / Voices\n"
        "| Character / Voice | Role | Register / Formality | Pronouns / Address | Speech Style & Habits | Avoid |\n"
        "|---|---|---|---|---|---|\n"
        "| Kael (Hero) | Protagonist | Casual | I / you | Short clipped lines | Archaic phrasing |\n"
        "| Lady Mira / Oracle | Mentor | Formal | We / thou | Measured, poetic cadence | Modern slang |\n"
        "| <Character Name> | <role> | <reg> | <pron> | <style> | <avoid> |\n\n"
        "## Linguistic Brief\n"
        "- Target Language & Script: `ja` (Japanese)\n"
        "- Grammar / Syntax Focus: Natural SOV reordering\n"
        "- Avoid rigid translationese.\n",
        encoding="utf-8",
    )

    vb = parse_voice_bible(vb_path)
    assert not vb.is_empty
    assert vb.style_register["Tone / Audience"] == "Dark fantasy RPG"
    assert vb.style_notes == ["Keep combat callouts punchy."]
    assert len(vb.characters) == 2
    assert vb.characters[0].name == "Kael"
    assert vb.characters[0].aliases == ["Hero"]
    assert vb.characters[1].name == "Lady Mira"
    assert vb.characters[1].aliases == ["Oracle"]
    assert vb.linguistic_brief["Target Language & Script"] == "`ja` (Japanese)"
    assert vb.linguistic_notes == ["Avoid rigid translationese."]

    # Combined glossary.md parses both Glossary and VoiceBible cleanly without cross-contamination
    gl_path = tmp_path / "glossary.md"
    gl_path.write_text(
        "## Glossary\n"
        "| Source | Target | Notes |\n"
        "|---|---|---|\n"
        "| Mana Core | マナコア | Core item |\n\n"
        "## Forbidden translations\n"
        "- 魔力核 -> マナコア\n\n"
        "## Do not translate\n"
        "- AetherOS\n\n"
        "## Style & Register\n"
        "- Tone / Audience: Combined mode tone\n\n"
        "## Characters / Voices\n"
        "- **Narrator**: Calm third-person chronicler\n",
        encoding="utf-8",
    )
    g = parse_glossary(gl_path)
    assert g.pairs == [("Mana Core", "マナコア")]
    assert g.forbidden == [("魔力核", "マナコア")]
    assert g.excluded == ["AetherOS"]

    combined_vb = parse_voice_bible(gl_path)
    assert combined_vb.style_register["Tone / Audience"] == "Combined mode tone"
    assert len(combined_vb.characters) == 1
    assert combined_vb.characters[0].name == "Narrator"

    # When both voice-bible.md and combined glossary.md exist, voice-bible.md takes precedence
    loaded_pref = load_voice_bible(glossary_path=gl_path)
    assert loaded_pref is not None
    assert loaded_pref.style_register["Tone / Audience"] == "Dark fantasy RPG"
    assert [c.name for c in loaded_pref.characters] == ["Kael", "Lady Mira"]

    # Removing voice-bible.md falls back to combined glossary.md
    vb_path.unlink()
    loaded_fallback = load_voice_bible(glossary_path=gl_path)
    assert loaded_fallback is not None
    assert loaded_fallback.style_register["Tone / Audience"] == "Combined mode tone"


def test_voice_bible_template_parses_empty_and_setup_includes_new_files(tmp_path):
    tpl = ROOT / "skills/tlate/assets/voice-bible-template.md"
    vb = parse_voice_bible(tpl)
    assert vb.is_empty

    ws = tmp_path / "ws"
    r = cli("setup", ws)
    assert r.returncode == 0, r.stderr
    assert (ws / "skills/tlate/assets/voice-bible-template.md").is_file()
    assert (ws / "skills/tlate/references/voice-and-quality.md").is_file()


def test_count_term_nonlatin_and_nospace_scripts():
    # Japanese & mixed ASCII+CJK
    assert count_term("興味曲線", "興味曲線が上昇します。興味曲線は重要です。") == 2
    assert count_term("HP回復", "最大HP回復薬とHP回復魔法") == 2
    assert count_term("HP回復", "PHP回復ツール") == 0

    # Chinese
    assert count_term("人工智能", "人工智能技术发展迅速，人工智能改变世界。") == 2

    # Thai, Lao, Khmer, Myanmar, Tibetan
    assert count_term("ระบบแปลภาษา", "การใช้งานระบบแปลภาษาอัตโนมัติ") == 1
    assert count_term("ລະບົບແປ", "ການນຳໃຊ້ລະບົບແປພາສາ") == 1
    assert count_term("ប្រព័ន្ធបកប្រែ", "ការប្រើប្រាស់ប្រព័ន្ធបកប្រែ") == 1
    assert count_term("ဘာသာပြန်", "အလိုအလျောက်ဘာသာပြန်စနစ်") == 1
    assert count_term("སྐད་བསྒྱུར", "འཕྲུལ་ཆས་སྐད་བསྒྱུར་མ་ལག") == 1

    # Space-delimited scripts preserve whole-word boundaries
    assert count_term("art", "part of the art of war") == 1
    assert count_term("система", "Новая система работает. Подсистема молчит.") == 1
    assert count_term("نظام", "هذا نظام جديد ومفيد.") == 1
    assert count_term("번역기", "이 번역기 성능이 좋습니다.") == 1


def test_scan_candidates_multilingual_scripts():
    ja_texts = [
        "「魔法剣士」はステータス画面でクリティカル率を確認します。",
        "「魔法剣士」のステータス画面とクリティカル率を共有します。",
    ]
    ja_cands = dict(scan_candidates(ja_texts, top=20, min_count=2, source_lang="ja"))
    assert "魔法剣士" in ja_cands
    assert "ステータス" in ja_cands
    assert "クリティカル" in ja_cands

    zh_texts = [
        "《星际引擎》展示了人工智能的核心架构。",
        "《星际引擎》在人工智能测试中表现优异。",
        "人工智能技术持续进化。",
    ]
    zh_cands = dict(scan_candidates(zh_texts, top=20, min_count=2, source_lang="zh"))
    assert "星际引擎" in zh_cands
    assert "人工智能" in zh_cands
    # Redundant strict sub-ngrams with identical count are pruned
    assert "人工" not in zh_cands and "工智" not in zh_cands

    ko_texts = [
        "번역 엔진은 문서 구조를 유지합니다.",
        "번역 엔진은 일관성을 보장합니다.",
    ]
    ko_cands = dict(scan_candidates(ko_texts, top=20, min_count=2, source_lang="ko"))
    assert "번역 엔진은" in ko_cands or "번역" in ko_cands

    other_texts = [
        "Система Перевода обеспечивает точность данных.",
        "Система Перевода проверяет формат текста.",
        "النظام الذكي يعالج الملفات بأمان.",
        "النظام الذكي يحافظ على التنسيق.",
        "अनुवाद प्रणाली दस्तावेज़ को सुरक्षित रखती है।",
        "अनुवाद प्रणाली सभी टैग बचाती है।",
        "ระบบแปลภาษาอัตโนมัติทำงานได้ดี",
        "ระบบแปลภาษาอัตโนมัติช่วยลดข้อผิดพลาด",
    ]
    other_cands = dict(scan_candidates(other_texts, top=40, min_count=2, source_lang="auto"))
    assert "Система Перевода" in other_cands
    assert "النظام الذكي" in other_cands
    assert "अनुवाद प्रणाली" in other_cands
    assert "ระบบแปลภาษาอัตโนมัติ" in other_cands


def test_voice_bible_injection_in_stable_prefix_batch_and_pilot(tmp_path):
    res_dir = tmp_path / "proj_JA_20261202"
    work_dir = res_dir / "work"
    work_dir.mkdir(parents=True)

    gl_path = res_dir / "glossary.md"
    gl_path.write_text(
        "## Glossary\n| EN | JA |\n|---|---|\n| Mana | マナ |\n\n"
        "## Style & Register\n- Tone: Should be overridden by voice-bible.md\n",
        encoding="utf-8",
    )
    vb_path = res_dir / "voice-bible.md"
    vb_path.write_text(
        "## Style & Register\n"
        "- Tone: Crisp tactical dialogue\n\n"
        "## Characters / Voices\n"
        "| Character | Role | Register | Pronouns | Speech Style | Avoid |\n"
        "|---|---|---|---|---|---|\n"
        "| Kael | Captain | Casual | ore / omae | Blunt commands | Polite keigo |\n"
        "| Mira | Scholar | Polite | watashi / anata | Measured analysis | Rough slang |\n"
        "| Ghost | Hidden | Archaic | ware | Cryptic whispers | Modern idioms |\n\n"
        "## Linguistic Brief\n"
        "- Script: Natural Kanji + Kana balance\n",
        encoding="utf-8",
    )

    segs = [
        Segment(id="s1", type="dialogue", text="Move out now, squad!", style={"speaker": "Kael"}),
        Segment(id="s2", type="dialogue", text="The Mana reading is unstable, Kael.", style={"speaker": "Mira"}),
        Segment(id="s3", type="paragraph", text="A quiet wind swept the canyon."),
    ]
    seg_path = work_dir / "segments.jsonl"
    seg_path.write_text("".join(s.to_json() + "\n" for s in segs), encoding="utf-8")

    # Auto-detection of <result>/voice-bible.md and per-batch speaker/name matching
    r_batch = cli(
        "batch",
        seg_path,
        "--to",
        "ja",
        "--max-tokens",
        "28",
        "--glossary",
        gl_path,
    )
    assert r_batch.returncode == 0, r_batch.stderr
    summary = json.loads(r_batch.stdout)
    assert Path(summary["voice_bible_file"]) == vb_path
    assert summary["voice_tokens"] > 0

    prefix_text = Path(summary["stable_prefix_file"]).read_text(encoding="utf-8")
    assert "## Style & Register" in prefix_text
    assert "Crisp tactical dialogue" in prefix_text
    assert "## Characters / Voices" in prefix_text
    assert "| Kael | Captain |" in prefix_text
    assert "## Linguistic Brief" in prefix_text

    bdir = Path(summary["batch_dir"])
    idx = json.loads((bdir / "index.json").read_text(encoding="utf-8"))
    # Batch 1 has Kael; Batch 2 has Mira + Kael mentioned in text; Batch 3 has no character
    b1_voices = {v["name"] for v in idx["files"][0].get("voices", [])}
    b2_voices = {v["name"] for v in idx["files"][1].get("voices", [])}
    b3_voices = {v["name"] for v in idx["files"][2].get("voices", [])}
    assert b1_voices == {"Kael"}
    assert b2_voices == {"Kael", "Mira"}
    assert b3_voices == set()
    assert "Ghost" not in (b1_voices | b2_voices | b3_voices)

    # Explicit --voice-bible override works even from another folder
    custom_vb = tmp_path / "custom-vb.md"
    custom_vb.write_text(
        "## Style & Register\n- Tone: Custom Override Tone\n",
        encoding="utf-8",
    )
    r_custom = cli("batch", seg_path, "--to", "ja", "--voice-bible", custom_vb)
    assert r_custom.returncode == 0, r_custom.stderr
    c_summary = json.loads(r_custom.stdout)
    assert Path(c_summary["voice_bible_file"]) == custom_vb
    c_prefix = Path(c_summary["stable_prefix_file"]).read_text(encoding="utf-8")
    assert "Custom Override Tone" in c_prefix

    # Direct API check for render_stable_prefix + plan_batches
    vb_obj = parse_voice_bible(vb_path)
    rendered = render_stable_prefix(
        source_lang="en",
        target_lang="ja",
        style_guide_path="languages/ja/style-guide.md",
        voice_bible=vb_obj,
    )
    assert "Voice bible reference" in rendered
    plan = plan_batches(segs, {}, TranslationMemory(None), max_tokens=200, voice_bible=vb_obj)
    assert plan.voice_tokens > 0

    # Speaker diversification in select_pilot_segments
    dialogue_segs = [
        Segment(id=f"d{i:02d}", type="dialogue", text=f"Line {i} standard dialogue.", style={"speaker": sp})
        for i, sp in enumerate(
            ["Kael", "Kael", "Mira", "Kael", "Orin", "Kael", "Lyra", "Kael", "Soren", "Kael", "Vex", "Kael"]
        )
    ]
    sampled = select_pilot_segments(dialogue_segs, count=7)
    sampled_speakers = {s.style.get("speaker") for s in sampled}
    assert {"Kael", "Mira", "Orin", "Lyra", "Soren", "Vex"} <= sampled_speakers

    # Combined glossary fallback via CLI when no voice-bible.md exists
    src_md = tmp_path / "story.md"
    src_md.write_text("Hello world.\n", encoding="utf-8")
    comb_seg = tmp_path / "comb.jsonl"
    extract_to(src_md, comb_seg, target_lang="ja")
    vb_path.unlink()
    r_comb = cli("batch", comb_seg, "--glossary", gl_path)
    assert r_comb.returncode == 0, r_comb.stderr
    comb_prefix = Path(json.loads(r_comb.stdout)["stable_prefix_file"]).read_text(encoding="utf-8")
    assert "Should be overridden by voice-bible.md" in comb_prefix
