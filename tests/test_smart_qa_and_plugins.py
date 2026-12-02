"""Phase P10 tests: Smart QA (constraints, Voice Bible, CLDR plurals) and entry-point plugins."""

from __future__ import annotations

import json
import sys
import warnings
from pathlib import Path

from tlate.cli import main
from tlate.config import TlateConfig
from tlate.formats import (
    ENTRY_POINT_GROUP,
    all_handlers,
    get_handler,
    handler_for_path,
    reset_handler_cache,
)
from tlate.formats.base import ApplyOptions, FormatHandler, RenderReport
from tlate.glossary import load_voice_bible
from tlate.protect import DEFAULT_OPTIONS, mask, restore
from tlate.qa import (
    check_plural_categories,
    check_segment_constraints,
    check_voice_consistency,
    expected_plural_categories,
    run_qa,
)
from tlate.segments import Segment, read_segments, write_segments


def _write_tr_jsonl(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
    )


def _run_cli(argv: list[str], capsys) -> tuple[int, str, str]:
    try:
        rc = main(argv)
    except SystemExit as exc:
        rc = int(exc.code) if isinstance(exc.code, int) else 1
    captured = capsys.readouterr()
    return rc, captured.out, captured.err


def test_segment_constraints_chars_lines_bytes_and_cli(tmp_path):
    segs = [
        Segment(
            id="s1",
            type="cell",
            text="Hello ⟦P1⟧",
            style={"max_chars": 12, "max_lines": 1},
            loc={"row": 1},
            protect={"⟦P1⟧": "{user}"},
        ),
        Segment(
            id="s2",
            type="cell",
            text="Greeting",
            style={"max_bytes": 6},
            loc={"row": 2},
            protect={},
        ),
    ]
    trs_ok = {"s1": "Hi ⟦P1⟧!", "s2": "Halo"}
    warns_ok, checked_ok = check_segment_constraints(segs, trs_ok)
    assert checked_ok == 2
    assert warns_ok == []

    trs_bad = {"s1": "Hello there\n⟦P1⟧!", "s2": "Selamat pagi"}
    warns_bad, checked_bad = check_segment_constraints(segs, trs_bad)
    assert checked_bad == 2
    assert any("s1 exceeds max_chars" in w for w in warns_bad)
    assert any("s1 exceeds max_lines" in w for w in warns_bad)
    assert any("s2 exceeds max_bytes" in w for w in warns_bad)

    # Shift_JIS byte check + unencodable character check
    cfg = TlateConfig(max_bytes=6, encoding="shift_jis")
    sjis_segs = [Segment(id="s3", type="text", text="OK", style={}, loc={}, protect={})]
    w_fit, _ = check_segment_constraints(sjis_segs, {"s3": "あいう"}, config=cfg)
    assert w_fit == []  # 3 fullwidth kana = 6 bytes in Shift_JIS
    w_over, _ = check_segment_constraints(sjis_segs, {"s3": "あいうえ"}, config=cfg)
    assert any("s3 exceeds max_bytes (8 > 6, encoding=shift_jis)" in w for w in w_over)
    w_bad_enc, _ = check_segment_constraints(sjis_segs, {"s3": "Halo 😀"}, config=cfg)
    assert any("not encodable in shift_jis" in w for w in w_bad_enc)


def test_voice_consistency_separated_and_combined_without_prose_false_positives(tmp_path, capsys):
    src = tmp_path / "scene.rpy"
    src.write_text(
        'hero "Please proceed to the northern gate, comrade."\n'
        'villain "Hand over the crystal right now."\n',
        encoding="utf-8",
    )
    rc, init_out, _ = _run_cli(
        ["init", str(src), "--from", "en", "--to", "en", "--out-root", str(tmp_path / "res_root")],
        capsys,
    )
    assert rc == 0
    res_dir = Path(init_out.strip())
    rc, _, _ = _run_cli(["extract", str(src), "--result", str(res_dir)], capsys)
    assert rc == 0

    vb = res_dir / "voice-bible.md"
    vb.write_text(
        "# Voice Bible\n\n"
        "## Style & Register\n"
        "- **Global Avoid:** \"dude\", \"gonna\"\n\n"
        "## Characters / Voices\n"
        "### Hero\n"
        "- **Aliases:** hero\n"
        "- **Pronouns / Address:** formal second person\n"
        "- **Tone:** noble and restrained\n"
        "- **Avoid:** \"bruh\", casual contractions, passive voice\n\n"
        "### Villain\n"
        "- **Aliases:** villain\n"
        "- **Avoid:** polite suffixes\n",
        encoding="utf-8",
    )

    segs = read_segments(res_dir / "work" / "segments.jsonl")
    assert len(segs) == 2
    _write_tr_jsonl(
        res_dir / "work" / "translations" / "b1.jsonl",
        [
            {"id": segs[0].id, "text": "Hey bruh, we are gonna head north."},
            {"id": segs[1].id, "text": "Surrender the relic at once, dude."},
        ],
    )
    out = res_dir / "output" / "scene_EN.rpy"
    rc, _, _ = _run_cli(["apply", "--result", str(res_dir), "--out", str(out)], capsys)
    assert rc == 0

    rc, qa_out, _ = _run_cli(
        [
            "qa",
            str(src),
            str(out),
            "--result",
            str(res_dir),
            "--voice-bible",
            str(vb),
            "--json",
        ],
        capsys,
    )
    assert rc == 0
    payload = json.loads(qa_out)
    warns = payload["warnings"]
    assert any('speaker="hero"' in w and '"bruh"' in w for w in warns)
    assert any(segs[0].id in w and '"gonna"' in w for w in warns)
    assert any(segs[1].id in w and '"dude"' in w for w in warns)
    # Prose descriptors ("casual contractions", "passive voice", "polite suffixes") must not misfire
    assert not any("contractions" in w or "passive" in w or "polite" in w for w in warns)

    # Strict flag turns voice warning into exit 1
    rc_strict, _, _ = _run_cli(
        [
            "qa",
            str(src),
            str(out),
            "--result",
            str(res_dir),
            "--voice-bible",
            str(vb),
            "--strict",
            "--json",
        ],
        capsys,
    )
    assert rc_strict == 1


def test_voice_consistency_direct_unit_and_combined_glossary(tmp_path):
    glossary = tmp_path / "glossary.md"
    glossary.write_text(
        "# Glossary\n\n"
        "| Source | Target |\n|---|---|\n| crystal | crystal |\n\n"
        "## Style & Register\n"
        "- **Global Avoid:** slang, \"omg\"\n\n"
        "## Characters / Voices\n"
        "### Captain\n"
        "- **Avoid:** \"bro\"\n",
        encoding="utf-8",
    )
    segs = [
        Segment(id="v1", type="dialogue", text="Move out!", style={"speaker": "Captain"}, loc={}),
        Segment(id="v2", type="dialogue", text="All clear.", style={"speaker": "Guard"}, loc={}),
    ]
    seg_path = tmp_path / "segments.jsonl"
    tr_path = tmp_path / "tr.jsonl"
    write_segments(seg_path, segs, meta={"source_language": "en", "target_language": "en"})
    _write_tr_jsonl(tr_path, [{"id": "v1", "text": "Move out bro!"}, {"id": "v2", "text": "All omg clear."}])

    src_md = tmp_path / "s.md"
    tgt_md = tmp_path / "t.md"
    src_md.write_text("Move out!\n\nAll clear.\n", encoding="utf-8")
    tgt_md.write_text("Move out bro!\n\nAll omg clear.\n", encoding="utf-8")

    qa_res = run_qa(
        src_md,
        tgt_md,
        glossary=glossary,
        source_lang="en",
        target_lang="en",
        segments_path=seg_path,
        translations_path=tr_path,
    )
    vb_loaded = load_voice_bible(glossary_path=glossary)
    assert vb_loaded is not None
    direct_w, direct_n = check_voice_consistency(
        segs, {"v1": "Move out bro!", "v2": "All omg clear."}, vb_loaded
    )
    assert direct_n == 2 and len(direct_w) == 2
    assert any('speaker="Captain"' in w and '"bro"' in w for w in qa_res.warnings)
    assert any('avoided term "omg"' in w for w in qa_res.warnings)
    assert not any("slang" in w for w in qa_res.warnings)


def test_plural_category_validation_po_arb_android_xcstrings(tmp_path):
    assert expected_plural_categories("ja") == ("other",)
    assert expected_plural_categories("ru") == ("one", "few", "many", "other")
    assert expected_plural_categories("ar") == ("zero", "one", "two", "few", "many", "other")

    # 1. PO: Russian expects 4 forms [0..3]; only 2 given -> warning; German 2 forms -> clean note
    po_bad = tmp_path / "bad_ru.po"
    po_bad.write_text(
        'msgid ""\nmsgstr ""\n"Language: ru\\n"\n\n'
        'msgid "%d file"\nmsgid_plural "%d files"\nmsgstr[0] "%d файл"\nmsgstr[1] "%d файла"\n',
        encoding="utf-8",
    )
    w_po, _ = check_plural_categories(po_bad, "po", "ru")
    assert len(w_po) == 1 and "expected 3 form(s)" in w_po[0]

    po_ok = tmp_path / "ok_de.po"
    po_ok.write_text(
        'msgid ""\nmsgstr ""\n"Language: de\\n"\n\n'
        'msgid "%d file"\nmsgid_plural "%d files"\nmsgstr[0] "%d Datei"\nmsgstr[1] "%d Dateien"\n',
        encoding="utf-8",
    )
    w_po_ok, n_po_ok = check_plural_categories(po_ok, "po", "de")
    assert w_po_ok == []
    assert any("Plural categories validated" in n for n in n_po_ok)

    # 2. ARB: Arabic missing zero/two/few/many; English one+other passes even with =0 and nested braces
    arb_bad = tmp_path / "bad_ar.arb"
    arb_bad.write_text(
        json.dumps(
            {
                "@@locale": "ar",
                "files": "{count, plural, one{{count} ملف} other{{count} ملفات}}",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    w_arb, _ = check_plural_categories(arb_bad, "arb", "ar")
    assert len(w_arb) == 1 and "zero, two, few, many" in w_arb[0]

    arb_ok = tmp_path / "ok_en.arb"
    arb_ok.write_text(
        json.dumps(
            {
                "@@locale": "en",
                "files": "{count, plural, =0{No files} one{{count} file} other{{count} files}}",
            }
        ),
        encoding="utf-8",
    )
    w_arb_ok, n_arb_ok = check_plural_categories(arb_ok, "arb", "en")
    assert w_arb_ok == []
    assert any("Plural categories validated" in n for n in n_arb_ok)

    # 3. Android XML: Russian missing few/many; Japanese with other passes
    ax_bad = tmp_path / "ru_strings.xml"
    ax_bad.write_text(
        '<resources><plurals name="docs"><item quantity="one">%d</item>'
        '<item quantity="other">%d</item></plurals></resources>\n',
        encoding="utf-8",
    )
    w_ax, _ = check_plural_categories(ax_bad, "android-xml", "ru")
    assert len(w_ax) == 1 and "few, many" in w_ax[0]

    ax_ok = tmp_path / "ja_strings.xml"
    ax_ok.write_text(
        '<resources><plurals name="docs"><item quantity="other">%d件</item></plurals></resources>\n',
        encoding="utf-8",
    )
    w_ax_ok, n_ax_ok = check_plural_categories(ax_ok, "android-xml", "ja")
    assert w_ax_ok == []
    assert any("Plural categories validated" in n for n in n_ax_ok)

    # 4. Apple .xcstrings: Arabic missing zero/two/few/many; German one+other passes
    xcs = tmp_path / "Localizable.xcstrings"
    xcs.write_text(
        json.dumps(
            {
                "sourceLanguage": "en",
                "version": "1.0",
                "strings": {
                    "items": {
                        "localizations": {
                            "ar": {
                                "variations": {
                                    "plural": {
                                        "one": {"stringUnit": {"state": "translated", "value": "عنصر"}},
                                        "other": {"stringUnit": {"state": "translated", "value": "عناصر"}},
                                    }
                                }
                            },
                            "de": {
                                "variations": {
                                    "plural": {
                                        "one": {"stringUnit": {"state": "translated", "value": "%d Element"}},
                                        "other": {"stringUnit": {"state": "translated", "value": "%d Elemente"}},
                                    }
                                }
                            },
                        }
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    w_xcs_ar, _ = check_plural_categories(xcs, "apple-xcstrings", "ar")
    assert len(w_xcs_ar) == 1 and "zero, two, few, many" in w_xcs_ar[0]
    w_xcs_de, n_xcs_de = check_plural_categories(xcs, "apple-xcstrings", "de")
    assert w_xcs_de == []
    assert any("Plural categories validated" in n for n in n_xcs_de)


def test_project_qa_combines_constraints_voice_and_crossfile(tmp_path, capsys):
    src_dir = tmp_path / "src_proj"
    src_dir.mkdir()
    (src_dir / "a.csv").write_text(
        "key,source,speaker,max_chars\n"
        "k1,Open the ancient gate.,hero,15\n",
        encoding="utf-8",
    )
    (src_dir / "b.json").write_text(
        json.dumps({"gate": "Open the ancient gate."}),
        encoding="utf-8",
    )

    rc, init_out, _ = _run_cli(
        ["init", str(src_dir), "--from", "en", "--to", "en", "--out-root", str(tmp_path / "res_proj_root")],
        capsys,
    )
    assert rc == 0
    res_dir = Path(init_out.strip())
    rc, _, _ = _run_cli(["extract", str(src_dir), "--result", str(res_dir)], capsys)
    assert rc == 0

    (res_dir / "voice-bible.md").write_text(
        "## Style & Register\n- Tone: formal\n\n"
        "## Characters / Voices\n### Hero\n- **Aliases:** hero\n- **Avoid:** \"dude\"\n",
        encoding="utf-8",
    )

    segs = read_segments(res_dir / "work" / "segments.jsonl")
    assert len(segs) == 2
    _write_tr_jsonl(
        res_dir / "work" / "translations" / "b1.jsonl",
        [
            {"id": segs[0].id, "text": "Open it dude right now please."},  # violates max_chars=15 AND Avoid "dude"
            {"id": segs[1].id, "text": "Unlock the ancient doorway."},  # differs from segs[0] duplicate source
        ],
    )
    rc, _, _ = _run_cli(["apply", "--result", str(res_dir)], capsys)
    assert rc == 0

    rc, qa_out, _ = _run_cli(["qa", "--result", str(res_dir), "--json"], capsys)
    assert rc == 0
    warns = json.loads(qa_out)["warnings"]
    assert any("exceeds max_chars" in w for w in warns)
    assert any('speaker="hero"' in w and '"dude"' in w for w in warns)
    assert any("Inconsistent duplicate translations" in w for w in warns)


class _DummyPluginHandler(FormatHandler):
    name = "dummy-custom"
    extensions = (".dummy",)

    def extract(self, path: Path) -> list[Segment]:
        masked, protect = mask(Path(path).read_text(encoding="utf-8").strip(), DEFAULT_OPTIONS)
        return [Segment(id="dum0001", type="line", text=masked, style={}, loc={}, protect=protect)]

    def render(
        self,
        path: Path,
        segments: list[Segment],
        translations: dict[str, str],
        options: ApplyOptions,
    ) -> tuple[bytes, RenderReport]:
        out = [restore(translations[s.id], s.protect) for s in segments]
        return ("\n".join(out) + "\n").encode("utf-8"), RenderReport()


def test_entrypoint_plugin_discovery_and_fault_isolation(tmp_path, monkeypatch):
    class _FakeEP:
        def __init__(self, name: str, loader):
            self.name = name
            self._loader = loader

        def load(self):
            return self._loader()

    class _ShadowMarkdownHandler(_DummyPluginHandler):
        name = "markdown"
        extensions = (".shadow",)

    def _broken_loader():
        raise RuntimeError("boom plugin")

    fake_eps = [
        _FakeEP("dummy", lambda: _DummyPluginHandler),
        _FakeEP("broken", _broken_loader),
        _FakeEP("not_a_handler", lambda: object()),
        _FakeEP("shadow_md", lambda: _ShadowMarkdownHandler),
    ]

    def _fake_entry_points(*, group: str = ""):
        assert group == ENTRY_POINT_GROUP
        return fake_eps

    import importlib.metadata

    monkeypatch.setattr(importlib.metadata, "entry_points", _fake_entry_points)
    reset_handler_cache()
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            handlers = all_handlers()
        assert any(h.name == "dummy-custom" for h in handlers)
        assert get_handler("dummy-custom").extensions == (".dummy",)
        sample = tmp_path / "sample.dummy"
        sample.write_text("Hello plugin {x}\n", encoding="utf-8")
        picked = handler_for_path(sample)
        assert picked.name == "dummy-custom"
        # Built-in markdown handler remains protected from shadowing
        assert get_handler("markdown").extensions != (".shadow",)
        # Broken / invalid / shadowing plugins warned without crashing core handlers
        warn_msgs = [str(w.message) for w in caught]
        assert any("boom plugin" in m for m in warn_msgs)
        assert any("expected FormatHandler" in m for m in warn_msgs)
        assert any("conflicts with an already registered handler" in m for m in warn_msgs)
    finally:
        reset_handler_cache()
        assert all_handlers()  # restore built-in cache cleanly


# Keep sys imported check happy
assert sys.version_info >= (3, 12)
