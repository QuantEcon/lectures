"""tools/visual-compare: two builds of a site screenshotted page by page and
compared (QuantEcon/project-monorepo#80).

The browser part (serving, Playwright's captures, the images) runs only when
the tool is invoked, so these tests import the tool and check its plain
functions without a browser, Pillow or NumPy: the <head> comparison, the
diff statistics (bands of differing rows, rows aligned across a shift), the
classification of failed requests and console errors, the images' file
names, and the report.
"""

from __future__ import annotations

import argparse
import importlib.machinery
import importlib.util
import subprocess
import sys
import types

import pytest

from conftest import TOOLS_DIR

TOOL = TOOLS_DIR / "visual-compare"


def load_tool():
    loader = importlib.machinery.SourceFileLoader("qe_visual_compare", str(TOOL))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


vc = load_tool()


def test_importing_the_tool_loads_no_browser_and_no_imaging_library():
    code = ("import importlib.machinery, importlib.util, sys;"
            f"l = importlib.machinery.SourceFileLoader('vc', {str(TOOL)!r});"
            "m = importlib.util.module_from_spec(importlib.util.spec_from_loader('vc', l)); l.exec_module(m);"
            "print(sorted(k for k in ('playwright', 'PIL', 'numpy') if k in sys.modules))")
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert res.returncode == 0 and res.stdout.strip() == "[]", res.stderr


# --- The <head> ---------------------------------------------------------------

REL = {"css": "stylesheet", "preload": "preload", "icon": "icon"}


def head(*items, inline=(), meta=()):
    tags = []
    for kind, url in items:
        tags.append(f'<script src="{url}"></script>' if kind == "js" else f'<link rel="{REL[kind]}" href="{url}">')
    tags += [f"<script>{s}</script>" for s in inline]
    tags += [f'<meta name="{k}" content="{v}">' for k, v in meta]
    return f"<html><head>{''.join(tags)}</head><body><script src='_static/late.js'></script></body></html>"


THEME = ("css", "_static/styles/theme.css?digest=abc")
SCRIPT = ("js", "_static/scripts/theme.js?digest=def")


def test_two_identical_heads_have_the_same_assets_in_the_same_order():
    raw = head(THEME, SCRIPT, ("icon", "_static/favicon.png"), inline=("var x = 1;",), meta=(("generator", "Sphinx"),))
    h = vc.compare_heads(raw, raw)
    assert h["same"] == ["css _static/styles/theme.css?digest=abc", "icon _static/favicon.png",
                         "js _static/scripts/theme.js?digest=def"]
    assert h["query_differs"] == h["only_ref"] == h["only_cand"] == [] and h["order_same"]
    assert h["inline_scripts"]["identical"] and h["meta_differs"] == {} and h["generator"] == ["Sphinx", "Sphinx"]
    assert h["digests"] == {"ref": ["digest=abc", "digest=def"], "cand": ["digest=abc", "digest=def"]}


def test_a_heads_digest_an_asset_on_one_side_and_the_order_are_compared():
    a = head(THEME, SCRIPT, ("js", "_static/old.js"))
    b = head(SCRIPT, ("css", "_static/styles/theme.css?digest=xyz"), ("preload", "_static/font.woff2"))
    h = vc.compare_heads(a, b)
    assert h["query_differs"] == ["css _static/styles/theme.css: ?digest=abc -> ?digest=xyz"]
    assert h["only_ref"] == ["js _static/old.js"] and h["only_cand"] == ["preload _static/font.woff2"]
    assert not h["order_same"]
    # A script after </head> is not the head's.
    assert not any("late.js" in s for k in ("same", "only_ref", "only_cand") for s in h[k])


def test_a_heads_inline_scripts_and_meta_tags_are_compared():
    a = head(THEME, inline=("var thebe = 1;", "var mathjax = 3;"), meta=(("og:title", "Job Search VI"),))
    b = head(THEME, inline=("var thebe = 1;", "var mathjax = 4;"), meta=(("og:title", "Job Search VII"),))
    h = vc.compare_heads(a, b)
    assert h["inline_scripts"] == {"ref": 2, "cand": 2, "identical": False,
                                   "only_ref": ["var mathjax = 3;"], "only_cand": ["var mathjax = 4;"]}
    assert h["meta_differs"] == {"og:title": ["Job Search VI", "Job Search VII"]}


def test_a_repeated_head_asset_is_counted_and_its_place_in_the_order_compared():
    a, b = ("js", "_static/a.js"), ("js", "_static/b.js")
    # A repeat on both sides, in the same place, is the same.
    h = vc.compare_heads(head(a, b, a), head(a, b, a))
    assert h["same"] == ["js _static/a.js", "js _static/a.js", "js _static/b.js"] and h["order_same"]
    assert h["count_differs"] == h["query_differs"] == h["only_ref"] == h["only_cand"] == []
    # A script loaded twice (it runs twice) is counted, and its second place breaks the order.
    h = vc.compare_heads(head(a, b), head(a, b, a))
    assert h["count_differs"] == ["js _static/a.js: 1 -> 2"] and not h["order_same"]
    assert h["same"] == ["js _static/b.js"] and h["query_differs"] == h["only_ref"] == h["only_cand"] == []
    # The repeat moved: the counts agree and the order does not.
    h = vc.compare_heads(head(a, b, a), head(a, a, b))
    assert h["count_differs"] == [] and not h["order_same"]
    # Every tag's query is compared, not only the last one's; a count that differs shows them.
    h = vc.compare_heads(head(("js", "_static/a.js?v=2"), ("js", "_static/a.js?v=1")),
                         head(("js", "_static/a.js?v=1"), ("js", "_static/a.js?v=1")))
    assert h["query_differs"] == ["js _static/a.js: ?v=2, ?v=1 -> ?v=1, ?v=1"] and h["same"] == []
    assert vc.compare_heads(head(THEME), head(THEME, THEME))["count_differs"] == [
        "css _static/styles/theme.css: 1 -> 2 (?digest=abc -> ?digest=abc, ?digest=abc)"]
    # A repeat on one side only is listed as often as it comes.
    assert vc.compare_heads(head(a, a), head(b))["only_ref"] == ["js _static/a.js", "js _static/a.js"]
    assert vc.compare_heads(head(b), head(a, a))["only_cand"] == ["js _static/a.js", "js _static/a.js"]


# --- Diff statistics ------------------------------------------------------------

def test_rows_close_together_are_one_band_and_the_largest_band_comes_first():
    # (y, first differing column, last + 1, differing pixels)
    rows = [(10, 5, 20, 15), (30, 0, 8, 8), (34, 50, 60, 10), (100, 7, 9, 2)]
    assert vc.bands(rows) == [
        {"y": [10, 35], "x": [0, 60], "pixels": 33},   # 30 is 20 rows after 10, 34 four after 30
        {"y": [100, 101], "x": [7, 9], "pixels": 2},   # 66 rows after 34: a band of its own
    ]


def test_a_band_ends_where_the_gap_passes_its_limit():
    assert [b["y"] for b in vc.bands([(0, 0, 1, 1), (24, 0, 1, 1)])] == [[0, 25]]
    assert sorted(b["y"] for b in vc.bands([(0, 0, 1, 1), (25, 0, 1, 1)])) == [[0, 1], [25, 26]]


def test_the_raw_statistics_keep_the_eight_largest_bands():
    rows = [(100 * i, 0, i + 1, i + 1) for i in range(10)]
    stats = vc.raw_summary(55, 100, 1000, vc.bands(rows), (0, 0, 10, 901))
    assert stats["pct"] == 0.055 and stats["pixels"] == 55 and stats["bbox"] == [0, 0, 10, 901]
    assert stats["n_bands"] == 10 and [b["pixels"] for b in stats["bands"]] == [10, 9, 8, 7, 6, 5, 4, 3]
    assert vc.raw_summary(0, 10, 10, [], None) == {"pct": 0.0, "pixels": 0, "bbox": None, "bands": [], "n_bands": 0}


def test_identical_shots_have_no_aligned_region():
    rows = [1] * 50 + [2] * 30 + [3] * 50
    regions = vc.align_rows(rows, list(rows))
    assert regions == [] and vc.aligned_summary(regions, 130, 130) == {
        "changed_rows": 0, "changed_rows_pct": 0.0, "regions": []}


def test_content_inserted_is_one_region_and_what_moved_below_it_is_not_a_change():
    a = [1] * 100 + [2] * 100 + [3] * 100
    b = [1] * 100 + [9] * 60 + [2] * 100 + [3] * 100
    regions = vc.align_rows(a, b)
    assert regions == [{"ref": [100, 100], "cand": [100, 160], "rows": 60}]
    assert vc.aligned_summary(regions, 300, 360) == {"changed_rows": 60, "changed_rows_pct": 16.67, "regions": regions}


def test_two_changes_close_together_are_one_region_and_far_apart_two():
    a = [1] * 100 + [2] * 10 + [3] * 30 + [4] * 10 + [5] * 100
    near = [1] * 100 + [7] * 10 + [3] * 30 + [8] * 10 + [5] * 100
    assert vc.align_rows(a, near) == [{"ref": [100, 150], "cand": [100, 150], "rows": 50}]
    a = [1] * 100 + [2] * 10 + [3] * 40 + [4] * 10 + [5] * 100
    far = [1] * 100 + [7] * 10 + [3] * 40 + [8] * 10 + [5] * 100
    assert vc.align_rows(a, far) == [{"ref": [100, 110], "cand": [100, 110], "rows": 10},
                                     {"ref": [150, 160], "cand": [150, 160], "rows": 10}]


def test_the_shorter_side_of_a_region_does_not_shorten_it():
    a = [1] * 100 + [2] * 5 + [3] * 100
    b = [1] * 100 + [6] * 20 + [3] * 100
    assert vc.align_rows(a, b) == [{"ref": [100, 105], "cand": [100, 120], "rows": 20}]


# --- Classification -------------------------------------------------------------

REF = "https://quantecon.github.io/lecture-dp/"
CAND = "http://127.0.0.1:50123/lecture-dp/"


def capture(failed=(), console=(), page_errors=(), static=None, height=1000):
    return {"failed": list(failed), "console_errors": list(console), "page_errors": list(page_errors),
            "static": static or {}, "scroll_y_at_shot": 0, "download_checks": {},
            "probe": {"scrollHeight": height, "broken_images": [], "mjx_errors": 0, "landmarks": {}, "styles": {},
                      "fonts_loaded": [], "fonts_failed": [], "fa_icons": 2, "feather_icons": 10, "stylesheets": 9,
                      "images": 3, "mjx_containers": 5, "title": "T", "h1": "T", "scrollWidth": 1280}}


def results(*pairs, assets=None, static_only=None):
    return {"reference": REF, "candidate": CAND, "ref_label": "live", "cand_label": "candidate", "tolerance": 0,
            "settle_ms": 1500, "viewport_height": 900, "started": "s", "finished": "f", "pairs": list(pairs),
            "assets": assets or {}, "static_only": static_only or {}}


def test_the_same_failure_on_both_sides_is_not_one_sided_whatever_the_address_or_the_servers_text():
    ref = capture(failed=[{"url": "https://quantecon.github.io/_static/img/code-block-fade.png", "status": 404}],
                  console=["Failed to load resource: the server responded with a status of 404 ()"])
    cand = capture(failed=[{"url": "http://127.0.0.1:50123/_static/img/code-block-fade.png", "status": 404}],
                   console=["Failed to load resource: the server responded with a status of 404 (File not found)"])
    assert vc.error_keys(ref, REF) == vc.error_keys(cand, CAND)
    assert vc.one_sided(results({"page": "amss3.html", "width": 1280, "ref": ref, "cand": cand})) == []


def test_a_failure_or_error_on_one_side_only_is_classified_by_its_side():
    ref = capture(console=["Identifier 'THEBE_JS_URL' has already been declared"])
    cand = capture(failed=[{"url": CAND + "_static/scripts/theme.js", "status": None, "error": "net::ERR_CONNECTION_RESET"}],
                   console=["Identifier 'THEBE_JS_URL' has already been declared"],
                   page_errors=["TypeError: x is undefined"])
    got = vc.one_sided(results({"page": "intro.html", "width": 390, "ref": ref, "cand": cand}))
    assert got == [("intro.html", 390, "candidate", "error TypeError: x is undefined"),
                   ("intro.html", 390, "candidate", "failed net::ERR_CONNECTION_RESET <site>/_static/scripts/theme.js")]


def test_a_candidate_only_page_is_never_one_sided():
    assert vc.one_sided(results({"page": "mccall_risk.html", "width": 1280, "cand": capture(console=["boom"])})) == []


def test_static_files_both_sides_requested_are_the_ones_compared():
    pairs = [{"page": "a.html", "width": 1280, "ref": capture(static={"_static/a.css": 200, "_static/old.js": 200}),
              "cand": capture(static={"_static/a.css": 200, "_static/new.js": 200})},
             {"page": "b.html", "width": 1280, "cand": capture(static={"_static/only-here.js": 200})}]
    both, only = vc.static_requested(pairs)
    assert both == {"_static/a.css"} and only == {"ref": ["_static/old.js"], "cand": ["_static/new.js"]}


def test_a_site_relative_path_is_found_only_under_the_sites_address():
    assert vc.site_rel(REF + "_static/a.css?v=1", REF) == "_static/a.css"
    assert vc.site_rel("https://quantecon.github.io/other/_static/a.css", REF) is None
    assert vc.site_rel(REF + "x.pdf", None) is None


# --- File names -----------------------------------------------------------------

def test_a_page_in_a_subfolder_gets_a_flat_stem_that_no_other_page_shares():
    assert vc.stem_of("intro.html", 1280) == "intro@1280"   # a page at the top keeps its name
    assert vc.stem_of("sub/page.html", 390) == "sub%2Fpage@390"
    # the names a flattening could map sub/page.html to: the slash replaced, or its encoding not escaped
    pages = ["sub/page.html", "sub_page.html", "sub__page.html", "sub-page.html", "sub.page.html",
             "sub%2Fpage.html", "sub\\page.html", "sub/page/index.html", "sub%2Fpage%2Findex.html"]
    stems = [vc.stem_of(p, 390) for p in pages]
    assert len(set(stems)) == len(pages)
    assert not [s for s in stems if "/" in s or "\\" in s]


def test_a_page_in_a_subfolder_is_shot_into_the_shots_folders_themselves(tmp_path, monkeypatch):
    # The folders main() makes have no subfolders, and Pillow's saves make none (the
    # run stopped with FileNotFoundError before results.json). compare_pair imports
    # Pillow before anything else, so a stand-in lets it run as far as its two
    # captures, whose paths name the stem every image of the pair is saved under.
    class Stop(Exception):
        pass

    def stop(*args, **kwargs):
        raise Stop

    shots = []
    monkeypatch.setitem(sys.modules, "PIL", types.ModuleType("PIL"))
    monkeypatch.setattr(sys.modules["PIL"], "Image", types.SimpleNamespace(open=stop), raising=False)
    monkeypatch.setattr(vc, "capture", lambda browser, base, page, w, vh, settle, png, site_url=None: shots.append(png))
    args = argparse.Namespace(viewport_height=900, settle_ms=0)
    with pytest.raises(Stop):
        vc.compare_pair(args, tmp_path, None, "http://r/", "http://c/", None, "sub/page.html", 390, True, True, [])
    assert shots == [tmp_path / "shots/ref" / "sub%2Fpage@390.png", tmp_path / "shots/cand" / "sub%2Fpage@390.png"]


# --- The report -----------------------------------------------------------------

def test_the_summary_tables_the_pairs_and_lists_what_differs():
    ref = capture(console=["Identifier 'THEBE_JS_URL' has already been declared"], height=9394)
    cand = capture(console=["Identifier 'THEBE_JS_URL' has already been declared"], height=10293,
                   failed=[{"url": CAND + "_static/missing.png", "status": 404}])
    pair = {"page": "short_path.html", "width": 1280, "ref": ref, "cand": cand,
            "raw": {"pct": 29.97}, "aligned": {"changed_rows_pct": 20.9,
                                               "regions": [{"ref": [900, 1300], "cand": [900, 1650], "x": [300, 980]}]},
            "head": vc.compare_heads(head(THEME), head(("css", "_static/styles/theme.css?digest=new")))}
    only = {"page": "mccall_risk.html", "width": 1280, "cand": capture(height=13978)}
    assets = {"_static/a.css": {"ref": {"sha256": "1"}, "cand": {"sha256": "1"}, "identical": True},
              "_static/b.js": {"ref": {"sha256": "1"}, "cand": {"sha256": "2"}, "identical": False}}
    md = vc.summary_markdown(results(pair, only, assets=assets, static_only={"ref": [], "cand": ["_static/c.js"]}))
    assert "| short_path.html | 1280 | 9394 | 10293 | 29.97 | 20.9 | 1 | 0/1 | 1/1 | 0/0 | 0/0 |" in md
    assert "| mccall_risk.html | 1280 | - | 13978 | - | - | - | -/0 | -/0 | -/0 | -/0 |" in md
    assert "- short_path.html@1280 candidate only: failed 404 <site>/_static/missing.png" in md
    assert "- **short_path.html@1280**: ref 900-1300 -> cand 900-1650, x 300-980" in md
    assert "  - query_differs: css _static/styles/theme.css: ?digest=abc -> ?digest=new" in md
    assert "1 of 2 byte-identical." in md and "- differs: `_static/b.js`" in md
    assert "- requested only on cand: `_static/c.js`" in md


def test_the_summary_lists_a_head_asset_whose_count_differs():
    a, b = ("js", "_static/a.js"), ("js", "_static/b.js")
    pair = {"page": "intro.html", "width": 1280, "ref": capture(), "cand": capture(),
            "head": vc.compare_heads(head(a, b), head(a, b, a))}
    md = vc.summary_markdown(results(pair))
    assert "- **intro.html**: 1 assets identical incl. query; order same: False;" in md
    assert "  - count_differs: js _static/a.js: 1 -> 2\n" in md


def test_a_clean_comparison_says_none_where_nothing_failed():
    pair = {"page": "intro.html", "width": 390, "ref": capture(), "cand": capture(),
            "raw": {"pct": 0.0}, "aligned": {"changed_rows_pct": 0.0, "regions": []}}
    md = vc.summary_markdown(results(pair))
    one_sided = md.split("## On one side only")[1].split("##")[0]
    assert one_sided.strip().endswith("None.") and "- **intro.html@390**: none" in md
    assert "- **intro.html@390**: no differences" in md and "0 of 0 byte-identical." in md


# --- The command line -----------------------------------------------------------

@pytest.mark.parametrize("extra, message", [
    ((), "no HTML pages here"),
    (("--widths", "wide"), "--widths takes whole numbers"),
])
def test_a_usage_error_stops_before_any_browser(tmp_path, extra, message):
    if "--widths" in extra:
        (tmp_path / "index.html").write_text("<html></html>")
    res = subprocess.run([sys.executable, str(TOOL), "--reference", str(tmp_path), "--candidate", str(tmp_path),
                          "--pages", "index.html", "--out", str(tmp_path / "out"), *extra],
                         capture_output=True, text=True)
    assert res.returncode == 2 and message in res.stderr, res.stderr
    assert not (tmp_path / "out").exists()
