"""Tests for Phase P9: game/template tag protection, non-UTF-8 encodings, and universal handlers."""

from __future__ import annotations

import codecs
import json
import tomllib
from pathlib import Path

import pytest
from helpers import cli

from tlate.config import load_config
from tlate.errors import ValidationError
from tlate.formats import handler_for_path
from tlate.formats.base import ApplyOptions
from tlate.pipeline import apply_translations, extract_to
from tlate.protect import GAME_OPTIONS, WEB_OPTIONS, mask, restore
from tlate.segments import read_segments


def test_game_and_template_tag_protection():
    sample = (
        r"\C[1]\N[1]\C[0] gains \V[1] HP \I[5]\.\|\! "
        "[b]Bold[/b] [player] [color=#ffcc00]Gold[/color] "
        "<color=#ff0000>Alert</color> <sprite=0> {w=0.5}{nw} "
        "Total: {0:N2} {% if active %}ok{% endif %}\nLine\\nBreak\\tTab\\rEnd"
    )
    masked, protect = mask(sample, GAME_OPTIONS)
    joined_vals = " ".join(protect.values())
    for expected_tok in (
        r"\C[1]",
        r"\N[1]",
        r"\C[0]",
        r"\V[1]",
        r"\I[5]",
        r"\.",
        r"\|",
        r"\!",
        "[b]",
        "[/b]",
        "[player]",
        "[color=#ffcc00]",
        "[/color]",
        "<color=#ff0000>",
        "</color>",
        "<sprite=0>",
        "{w=0.5}",
        "{nw}",
        "{0:N2}",
        "{% if active %}",
        "{% endif %}",
        r"\n",
        r"\t",
        r"\r",
    ):
        assert expected_tok in joined_vals, f"missing protected literal {expected_tok!r}"
    assert restore(masked, protect) == sample

    web_masked, web_prot = mask("{% for item in items %}Hello {{name}}! {% endfor %}", WEB_OPTIONS)
    assert "{% for item in items %}" in web_prot.values()
    assert "{{name}}" in web_prot.values()
    assert "{% endfor %}" in web_prot.values()
    assert restore(web_masked, web_prot) == "{% for item in items %}Hello {{name}}! {% endfor %}"


def test_non_utf8_encodings_roundtrip_and_unencodable_error(tmp_path):
    cases = [
        ("shift_jis", "こんにちは世界。\n"),
        ("cp932", "勇者レベルアップ！\n"),
        ("utf-16-le", "Hello world.\n"),
        ("utf-16-be", "Hello world.\n"),
        ("euc_kr", "안녕하세요 세계.\n"),
        ("gb18030", "你好世界。\n"),
        ("cp1252", "Café résumé.\n"),
    ]
    for idx, (enc, text) in enumerate(cases):
        src = tmp_path / f"doc_{idx}.txt"
        bom = codecs.BOM_UTF16_LE if enc == "utf-16-le" else (codecs.BOM_UTF16_BE if enc == "utf-16-be" else b"")
        src.write_bytes(bom + text.encode(enc))
        seg_path = tmp_path / f"doc_{idx}.jsonl"
        segs, meta = extract_to(src, seg_path, target_lang="fr", encoding=enc)
        assert meta["encoding"] == enc
        out = tmp_path / f"doc_{idx}_out.txt"
        apply_translations(
            src,
            seg_path,
            {segs[0].id: text.strip()},
            out,
            options=ApplyOptions(encoding=enc),
        )
        assert out.read_bytes() == src.read_bytes()

    # CLI --encoding + ValidationError when target characters cannot be encoded in cp1252
    cp_src = tmp_path / "latin.txt"
    cp_src.write_bytes("Hello world.\n".encode("cp1252"))
    r_init = cli("init", cp_src, "--from", "en", "--to", "ja", "--encoding", "cp1252", "--out-root", tmp_path / "out")
    assert r_init.returncode == 0, r_init.stderr
    res_dir = Path(r_init.stdout.strip())
    assert cli("extract", cp_src, "--result", res_dir).returncode == 0
    segs = read_segments(res_dir / "work" / "segments.jsonl")
    with pytest.raises(ValidationError, match="cannot be encoded as cp1252"):
        apply_translations(
            cp_src,
            res_dir / "work" / "segments.jsonl",
            {segs[0].id: "こんにちは世界。"},
            tmp_path / "bad_cp1252.txt",
            options=ApplyOptions(encoding="cp1252"),
        )


def test_csv_and_tsv_handlers(tmp_path):
    csv_src = tmp_path / "lines.csv"
    csv_src.write_text(
        "key,speaker,source,target,context,max_chars\n"
        'greet,Kael,"Hello [player]!","","Opening greeting",40\n'
        'bye,Mira,"See you soon.","","Farewell",30\n',
        encoding="utf-8",
    )
    seg_csv = tmp_path / "csv.jsonl"
    segs, _ = extract_to(csv_src, seg_csv, target_lang="es")
    assert segs[0].style["speaker"] == "Kael"
    assert segs[0].style["context"] == "Opening greeting"
    assert segs[0].style["max_chars"] == 40
    assert "[player]" in segs[0].protect.values()

    out_csv = tmp_path / "lines_ES.csv"
    apply_translations(
        csv_src,
        seg_csv,
        {segs[0].id: "¡Hola ⟦P1⟧!", segs[1].id: "Hasta pronto."},
        out_csv,
    )
    rendered_csv = out_csv.read_text(encoding="utf-8")
    assert '"Hello [player]!",¡Hola [player]!,' in rendered_csv or "Hello [player]!,¡Hola [player]!," in rendered_csv
    assert "See you soon.,Hasta pronto.,Farewell,30" in rendered_csv

    tsv_src = tmp_path / "ui.tsv"
    tsv_src.write_text("id\ttext\nbtn_ok\tConfirm\n", encoding="utf-8")
    seg_tsv = tmp_path / "tsv.jsonl"
    tsegs, _ = extract_to(tsv_src, seg_tsv, target_lang="fr")
    out_tsv = tmp_path / "ui_FR.tsv"
    apply_translations(tsv_src, seg_tsv, {tsegs[0].id: "Confirmer"}, out_tsv)
    assert out_tsv.read_text(encoding="utf-8") == "id\ttext\nbtn_ok\tConfirmer\n"


def test_properties_inifile_and_toml_handlers(tmp_path):
    prop_src = tmp_path / "messages.properties"
    prop_src.write_text(
        "# App messages\n"
        "app.title=Welcome {0}\n"
        "app.escaped=Caf\\u00e9 Menu\n",
        encoding="utf-8",
    )
    p_seg = tmp_path / "prop.jsonl"
    psegs, _ = extract_to(prop_src, p_seg, target_lang="fr")
    assert psegs[1].text == "Café Menu"
    p_out = tmp_path / "messages_FR.properties"
    apply_translations(
        prop_src,
        p_seg,
        {psegs[0].id: "Bienvenue ⟦P1⟧", psegs[1].id: "Menu Café"},
        p_out,
    )
    p_txt = p_out.read_text(encoding="utf-8")
    assert "# App messages\napp.title=Bienvenue {0}\napp.escaped=Menu Caf\\u00e9\n" == p_txt

    cfg_src = tmp_path / "settings.ini"
    cfg_src.write_text(
        "; Comment kept\n"
        "[Menu]\n"
        'title = "Start Game"\n'
        "subtitle = Press Enter\n",
        encoding="utf-8",
    )
    assert handler_for_path(cfg_src).name == "inifile"
    c_seg = tmp_path / "cfg.jsonl"
    csegs, _ = extract_to(cfg_src, c_seg, target_lang="de")
    assert csegs[0].loc["key"] == "Menu.title"
    c_out = tmp_path / "settings_DE.ini"
    apply_translations(
        cfg_src,
        c_seg,
        {csegs[0].id: "Spiel starten", csegs[1].id: "Enter drücken"},
        c_out,
    )
    assert c_out.read_text(encoding="utf-8") == (
        '; Comment kept\n[Menu]\ntitle = "Spiel starten"\nsubtitle = Enter drücken\n'
    )

    toml_src = tmp_path / "strings.toml"
    toml_src.write_text(
        '# Locale TOML\n'
        '[app]\n'
        'name = "Super Tool"\n'
        "hint = 'Click to open'\n",
        encoding="utf-8",
    )
    t_seg = tmp_path / "toml.jsonl"
    tsegs, _ = extract_to(toml_src, t_seg, target_lang="es")
    assert tsegs[0].loc["key"] == "app.name"
    t_out = tmp_path / "strings_ES.toml"
    apply_translations(
        toml_src,
        t_seg,
        {tsegs[0].id: "Súper Herramienta", tsegs[1].id: "Haz clic para abrir"},
        t_out,
    )
    parsed_toml = tomllib.loads(t_out.read_text(encoding="utf-8"))
    assert parsed_toml["app"]["name"] == "Súper Herramienta"
    assert "# Locale TOML" in t_out.read_text(encoding="utf-8")


def test_apple_strings_and_xcstrings_handlers(tmp_path):
    st_src = tmp_path / "Localizable.strings"
    st_src.write_text(
        '/* Button title */\n'
        '"save_btn" = "Save \\"Now\\"";\n',
        encoding="utf-8",
    )
    s_seg = tmp_path / "strings.jsonl"
    ssegs, _ = extract_to(st_src, s_seg, target_lang="fr")
    assert ssegs[0].style["context"] == "Button title"
    s_out = tmp_path / "Localizable_FR.strings"
    apply_translations(st_src, s_seg, {ssegs[0].id: 'Enregistrer "Maintenant"'}, s_out)
    assert '"save_btn" = "Enregistrer \\"Maintenant\\"";' in s_out.read_text(encoding="utf-8")

    xcs_src = tmp_path / "Localizable.xcstrings"
    xcs_src.write_text(
        json.dumps(
            {
                "sourceLanguage": "en",
                "version": "1.0",
                "strings": {
                    "Welcome": {
                        "comment": "Home banner",
                        "localizations": {"en": {"stringUnit": {"state": "translated", "value": "Welcome"}}},
                    },
                    "items_count": {
                        "localizations": {
                            "en": {
                                "variations": {
                                    "plural": {
                                        "one": {"stringUnit": {"state": "translated", "value": "%d item"}},
                                        "other": {"stringUnit": {"state": "translated", "value": "%d items"}},
                                    }
                                }
                            }
                        }
                    },
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    x_seg = tmp_path / "xcs.jsonl"
    xsegs, _ = extract_to(xcs_src, x_seg, target_lang="de")
    assert xsegs[0].style["context"] == "Home banner"
    assert [s.style.get("plural_category") for s in xsegs[1:]] == ["one", "other"]
    x_out = tmp_path / "Localizable_DE.xcstrings"
    apply_translations(
        xcs_src,
        x_seg,
        {xsegs[0].id: "Willkommen", xsegs[1].id: "⟦P1⟧ Element", xsegs[2].id: "⟦P1⟧ Elemente"},
        x_out,
        options=ApplyOptions(set_lang=True, lang="de"),
    )
    x_data = json.loads(x_out.read_text(encoding="utf-8"))
    assert x_data["strings"]["Welcome"]["localizations"]["de"]["stringUnit"]["value"] == "Willkommen"
    de_plurals = x_data["strings"]["items_count"]["localizations"]["de"]["variations"]["plural"]
    assert de_plurals["other"]["stringUnit"]["value"] == "%d Elemente"


def test_xliff_and_resx_handlers(tmp_path):
    xlf12 = tmp_path / "app12.xliff"
    xlf12.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">\n'
        '  <file original="app" source-language="en" target-language="en" datatype="plaintext">\n'
        "    <body>\n"
        '      <trans-unit id="u1"><source>Hello <ph id="1">{name}</ph></source><note>Greeting</note></trans-unit>\n'
        "    </body>\n"
        "  </file>\n"
        "</xliff>\n",
        encoding="utf-8",
    )
    x12_seg = tmp_path / "x12.jsonl"
    x12_segs, _ = extract_to(xlf12, x12_seg, target_lang="fr")
    assert x12_segs[0].style["context"] == "Greeting"
    x12_out = tmp_path / "app12_FR.xliff"
    apply_translations(
        xlf12,
        x12_seg,
        {x12_segs[0].id: x12_segs[0].text.replace("Hello", "Bonjour")},
        x12_out,
        options=ApplyOptions(set_lang=True, lang="fr"),
    )
    x12_txt = x12_out.read_text(encoding="utf-8")
    assert 'target-language="fr"' in x12_txt
    assert "<target>Bonjour" in x12_txt

    xlf20 = tmp_path / "app20.xlf"
    xlf20.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<xliff version="2.0" srcLang="en" xmlns="urn:oasis:names:tc:xliff:document:2.0">\n'
        '  <file id="f1">\n'
        '    <unit id="u1"><segment><source>Open file</source></segment></unit>\n'
        "  </file>\n"
        "</xliff>\n",
        encoding="utf-8",
    )
    x20_seg = tmp_path / "x20.jsonl"
    x20_segs, _ = extract_to(xlf20, x20_seg, target_lang="es")
    x20_out = tmp_path / "app20_ES.xlf"
    apply_translations(
        xlf20,
        x20_seg,
        {x20_segs[0].id: "Abrir archivo"},
        x20_out,
        options=ApplyOptions(set_lang=True, lang="es"),
    )
    x20_txt = x20_out.read_text(encoding="utf-8")
    assert 'trgLang="es"' in x20_txt and "<target>Abrir archivo</target>" in x20_txt

    resx_src = tmp_path / "Resources.resx"
    resx_src.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<root>\n"
        '  <data name="Title" xml:space="preserve">'
        "<value>Settings &amp; Tools</value><comment>Nav item</comment></data>\n"
        '  <data name="Icon" type="System.Drawing.Bitmap"><value>AAEAAAD</value></data>\n'
        "</root>\n",
        encoding="utf-8",
    )
    r_seg = tmp_path / "resx.jsonl"
    rsegs, _ = extract_to(resx_src, r_seg, target_lang="de")
    assert len(rsegs) == 1
    assert rsegs[0].style["context"] == "Nav item"
    r_out = tmp_path / "Resources_DE.resx"
    apply_translations(resx_src, r_seg, {rsegs[0].id: "Einstellungen & Werkzeuge"}, r_out)
    r_txt = r_out.read_text(encoding="utf-8")
    assert "Einstellungen &amp; Werkzeuge" in r_txt and "AAEAAAD" in r_txt


def test_web_formats_frontmatter_mdx_jsonc_and_jsts(tmp_path):
    # Frontmatter-aware Markdown via tlate.toml
    cfg_path = tmp_path / "tlate.toml"
    cfg_path.write_text("[formats.markdown]\ntranslate_frontmatter = true\n", encoding="utf-8")
    cfg = load_config(cfg_path)
    md_src = tmp_path / "post.md"
    md_src.write_text('---\ntitle: "Hello Guide"\nauthor: Alice\n---\n\n# Body Heading\n', encoding="utf-8")
    md_seg = tmp_path / "post.jsonl"
    msegs, _ = extract_to(md_src, md_seg, target_lang="fr", config=cfg)
    assert msegs[0].type == "frontmatter" and msegs[0].text == "Hello Guide"
    assert len(msegs) == 2  # author is not in DEFAULT_FRONTMATTER_KEYS
    md_out = tmp_path / "post_FR.md"
    apply_translations(md_src, md_seg, {msegs[0].id: "Guide Bonjour", msegs[1].id: "Titre"}, md_out)
    assert 'title: "Guide Bonjour"\nauthor: Alice' in md_out.read_text(encoding="utf-8")

    # MDX
    mdx_src = tmp_path / "page.mdx"
    mdx_src.write_text(
        "---\ntitle: Quick Start\n---\n\nimport {Callout} from './ui'\n\n# Welcome {userName}\n\n<Callout />\n",
        encoding="utf-8",
    )
    mdx_seg = tmp_path / "mdx.jsonl"
    xsegs, _ = extract_to(mdx_src, mdx_seg, target_lang="es")
    assert any(s.type == "frontmatter" for s in xsegs)
    assert not any("import" in s.text for s in xsegs)
    mdx_out = tmp_path / "page_ES.mdx"
    apply_translations(
        mdx_src,
        mdx_seg,
        {xsegs[0].id: "Inicio Rápido", xsegs[1].id: "Bienvenido ⟦P1⟧"},
        mdx_out,
    )
    mdx_txt = mdx_out.read_text(encoding="utf-8")
    assert "import {Callout} from './ui'" in mdx_txt and "# Bienvenido {userName}" in mdx_txt

    # JSONC / JSON5
    jsonc_src = tmp_path / "config.jsonc"
    jsonc_src.write_text(
        "{\n"
        "  // Header comment preserved\n"
        "  title: 'Hello World',\n"
        '  "ok": "Confirm",\n'
        "}\n",
        encoding="utf-8",
    )
    jc_seg = tmp_path / "jc.jsonl"
    jcsegs, _ = extract_to(jsonc_src, jc_seg, target_lang="de")
    jc_out = tmp_path / "config_DE.jsonc"
    apply_translations(jsonc_src, jc_seg, {jcsegs[0].id: "Hallo Welt", jcsegs[1].id: "Bestätigen"}, jc_out)
    jc_txt = jc_out.read_text(encoding="utf-8")
    assert "// Header comment preserved" in jc_txt and "title: 'Hallo Welt'" in jc_txt

    # TS locale export
    ts_src = tmp_path / "en.ts"
    ts_src.write_text(
        "export const en = {\n"
        "  // UI strings\n"
        "  greeting: 'Hello ${user}',\n"
        "  nested: {\n"
        '    cta: "Get Started",\n'
        "  },\n"
        "} as const;\n",
        encoding="utf-8",
    )
    ts_seg = tmp_path / "ts.jsonl"
    tssegs, _ = extract_to(ts_src, ts_seg, target_lang="fr")
    ts_out = tmp_path / "fr.ts"
    apply_translations(
        ts_src,
        ts_seg,
        {tssegs[0].id: "Bonjour ⟦P1⟧", tssegs[1].id: "Commencer"},
        ts_out,
    )
    ts_txt = ts_out.read_text(encoding="utf-8")
    assert "// UI strings" in ts_txt and "greeting: 'Bonjour ${user}'" in ts_txt and '} as const;' in ts_txt


def test_game_formats_and_declarative_script(tmp_path):
    # ASS subtitles
    ass_src = tmp_path / "subs.ass"
    ass_src.write_text(
        "[Script Info]\nTitle: Demo\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:01.00,0:00:04.00,Default,Kael,0,0,0,,{\\an8}Move out!\\NNow!\n",
        encoding="utf-8",
    )
    a_seg = tmp_path / "ass.jsonl"
    asegs, _ = extract_to(ass_src, a_seg, target_lang="es")
    assert asegs[0].style["speaker"] == "Kael"
    a_out = tmp_path / "subs_ES.ass"
    apply_translations(
        ass_src,
        a_seg,
        {asegs[0].id: asegs[0].text.replace("Move out!", "¡Avancen!").replace("Now!", "¡Ahora!")},
        a_out,
    )
    assert "{\\an8}¡Avancen!\\N¡Ahora!" in a_out.read_text(encoding="utf-8")

    # Ren'Py
    rpy_src = tmp_path / "script.rpy"
    rpy_src.write_text(
        "label start:\n"
        '    k "Welcome [player]!{w=0.5}"\n'
        "    menu:\n"
        '        "Enter castle":\n'
        "            jump castle\n",
        encoding="utf-8",
    )
    r_seg = tmp_path / "rpy.jsonl"
    rsegs, _ = extract_to(rpy_src, r_seg, target_lang="fr")
    assert rsegs[0].style["speaker"] == "k"
    assert rsegs[1].type == "choice"
    r_out = tmp_path / "script_FR.rpy"
    apply_translations(
        rpy_src,
        r_seg,
        {rsegs[0].id: rsegs[0].text.replace("Welcome", "Bienvenue"), rsegs[1].id: "Entrer dans le château"},
        r_out,
    )
    r_txt = r_out.read_text(encoding="utf-8")
    assert '    k "Bienvenue [player]!{w=0.5}"' in r_txt and '        "Entrer dans le château":' in r_txt

    # RPG Maker MV/MZ JSON
    rpg_src = tmp_path / "Map001.json"
    rpg_src.write_text(
        json.dumps(
            {
                "displayName": "Starter Town",
                "parallaxName": "BlueSky",
                "events": [
                    None,
                    {
                        "id": 1,
                        "name": "EV001",
                        "note": "internal note",
                        "pages": [
                            {
                                "image": {"characterName": "Actor1"},
                                "list": [
                                    {"code": 101, "indent": 0, "parameters": ["Actor1", 0, 0, 2, "Kael"]},
                                    {"code": 401, "indent": 0, "parameters": ["\\C[1]Watch out!\\C[0]"]},
                                    {"code": 102, "indent": 0, "parameters": [["Yes", "No"], 1, 0, 2, 0]},
                                    {"code": 241, "indent": 0, "parameters": [{"name": "Town1"}]},
                                ],
                            }
                        ],
                    },
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    assert handler_for_path(rpg_src).name == "rpgmaker-json"
    plain_json = tmp_path / "plain.json"
    plain_json.write_text('{"greeting": "Hello"}\n', encoding="utf-8")
    assert handler_for_path(plain_json).name == "json"

    rp_seg = tmp_path / "rpg.jsonl"
    rpsegs, _ = extract_to(rpg_src, rp_seg, target_lang="es")
    rp_keys = [s.loc["key"] for s in rpsegs]
    assert not any("parallaxName" in k or "characterName" in k or "Town1" in s.text for k, s in zip(rp_keys, rpsegs))
    dlg = next(s for s in rpsegs if "Watch out!" in s.text)
    assert dlg.style["speaker"] == "Kael"
    rp_out = tmp_path / "Map001_ES.json"
    tr_rpg = {s.id: s.text.replace("Watch out!", "¡Cuidado!").replace("Yes", "Sí") for s in rpsegs}
    apply_translations(rpg_src, rp_seg, tr_rpg, rp_out)
    rp_data = json.loads(rp_out.read_text(encoding="utf-8"))
    assert rp_data["parallaxName"] == "BlueSky"
    assert rp_data["events"][1]["pages"][0]["list"][1]["parameters"][0] == "\\C[1]¡Cuidado!\\C[0]"
    assert rp_data["events"][1]["pages"][0]["list"][2]["parameters"][0][0] == "Sí"

    # Lua locale table
    lua_src = tmp_path / "strings.lua"
    lua_src.write_text(
        "-- Locale table\n"
        "return {\n"
        '  title = "Main Menu",\n'
        '  ["quit_btn"] = \'Exit Game\',\n'
        "}\n",
        encoding="utf-8",
    )
    l_seg = tmp_path / "lua.jsonl"
    lsegs, _ = extract_to(lua_src, l_seg, target_lang="de")
    l_out = tmp_path / "strings_DE.lua"
    apply_translations(lua_src, l_seg, {lsegs[0].id: "Hauptmenü", lsegs[1].id: "Spiel beenden"}, l_out)
    l_txt = l_out.read_text(encoding="utf-8")
    assert 'title = "Hauptmenü"' in l_txt and "['quit_btn']" not in l_txt and "['Exit Game']" not in l_txt
    assert '["quit_btn"] = \'Spiel beenden\'' in l_txt

    # Yarn & Ink
    yarn_src = tmp_path / "scene.yarn"
    yarn_src.write_text(
        "title: Start\n---\n<<set $gold to 10>>\nKael: Welcome {$player}!\n-> Ask about quest\n===\n",
        encoding="utf-8",
    )
    y_seg = tmp_path / "yarn.jsonl"
    ysegs, _ = extract_to(yarn_src, y_seg, target_lang="fr")
    assert ysegs[0].style["speaker"] == "Kael" and ysegs[1].type == "choice"
    y_out = tmp_path / "scene_FR.yarn"
    apply_translations(
        yarn_src,
        y_seg,
        {ysegs[0].id: ysegs[0].text.replace("Welcome", "Bienvenue"), ysegs[1].id: "Demander la quête"},
        y_out,
    )
    y_txt = y_out.read_text(encoding="utf-8")
    assert "<<set $gold to 10>>" in y_txt and "Kael: Bienvenue {$player}!" in y_txt

    ink_src = tmp_path / "story.ink"
    ink_src.write_text(
        "=== intro ===\n"
        "Mira: Ready to depart? #happy\n"
        "* [Set sail] We leave at dawn. -> harbor\n",
        encoding="utf-8",
    )
    i_seg = tmp_path / "ink.jsonl"
    isegs, _ = extract_to(ink_src, i_seg, target_lang="es")
    assert isegs[0].style["speaker"] == "Mira" and isegs[1].type == "choice"
    i_out = tmp_path / "story_ES.ink"
    apply_translations(
        ink_src,
        i_seg,
        {
            isegs[0].id: "¿Lista para partir?",
            isegs[1].id: (
                isegs[1].text.replace("Set sail", "Zarpar").replace("We leave at dawn.", "Salimos al alba.")
            ),
        },
        i_out,
    )
    i_txt = i_out.read_text(encoding="utf-8")
    assert "Mira: ¿Lista para partir? #happy" in i_txt and "* [Zarpar] Salimos al alba. -> harbor" in i_txt

    # Declarative Script Handler driven by tlate.toml
    sc_cfg_path = tmp_path / "script_proj" / "tlate.toml"
    sc_cfg_path.parent.mkdir()
    sc_cfg_path.write_text(
        "[formats.script]\n"
        'extensions = [".dlg"]\n'
        '[[formats.script.rules]]\n'
        'pattern = \'^SAY\\s+(?P<speaker>\\w+)\\s+"(?P<text>[^"]+)"$\'\n'
        "unescape = true\n",
        encoding="utf-8",
    )
    dlg_src = sc_cfg_path.parent / "intro.dlg"
    dlg_src.write_text('CMD fade_in\nSAY Hero "Hello {name}!"\n', encoding="utf-8")
    sc_cfg = load_config(sc_cfg_path)
    sc_seg = tmp_path / "dlg.jsonl"
    sc_segs, _ = extract_to(dlg_src, sc_seg, target_lang="fr", config=sc_cfg)
    assert len(sc_segs) == 1 and sc_segs[0].style["speaker"] == "Hero"
    dlg_out = tmp_path / "intro_FR.dlg"
    apply_translations(
        dlg_src,
        sc_seg,
        {sc_segs[0].id: sc_segs[0].text.replace("Hello", "Bonjour")},
        dlg_out,
    )
    assert dlg_out.read_text(encoding="utf-8") == 'CMD fade_in\nSAY Hero "Bonjour {name}!"\n'
