"""Tests for the results site (decision D-022): its numbers match the data, its links exist, its text is safe."""

import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
PAGES = {p.name: p.read_text(encoding="utf-8") for p in sorted(SITE.glob("*.html"))}
HOME = PAGES["index.html"]
JS = (SITE / "app.js").read_text(encoding="utf-8")
CSS = (SITE / "style.css").read_text(encoding="utf-8")
DATA = {n: json.loads((SITE / f"data/{n}.json").read_text(encoding="utf-8")) for n in ("sympy", "rich")}
BLOB = re.compile(r"^https://github\.com/sahilsamant01/mergeguard/(?:blob|tree)/main/(.+)$")


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.text.append(data)


def parse(html):
    p = Page()
    p.feed(html)
    return p


def words(name):
    return re.sub(r"\s+", " ", " ".join(parse(PAGES[name]).text))


@pytest.fixture(params=sorted(PAGES))
def page(request):
    return parse(PAGES[request.param])


@pytest.fixture
def text():
    return words("index.html")


def test_the_headline_numbers_are_the_stored_held_out_ones(text):
    r = DATA["sympy"]["results"]
    s1 = r["heldout"]["s1"]
    assert f"{100 * s1['saved']:.1f}%" == "66.9%" and "66.9%" in text
    assert f"{s1['caught']:.0f} of {s1['failing']}" in text and f"{s1['commits']} sympy pull request commits" in text
    assert f"above about {100 * r['heldout_recall_lower_bound']:.0f}%, not 99%" in text


def test_the_hero_example_matches_its_record(text):
    c = next(c for c in DATA["sympy"]["commits"] if 29323 in c["prs"] and "failing" in c)
    picked = sum(map(len, c["picked"].values()))
    assert c["caught"]["s1"] and f"{c['test_files']} squares" in HOME and f"{picked} are filled in" in HOME
    assert f'data-total="{c["test_files"]}" data-picked="{picked}"' in HOME
    assert f"picks the {picked} teal ones: {c['seconds_run']:.0f} seconds of tests instead of {c['seconds'] / 60:.0f} minutes" in text


def test_the_example_check_on_the_home_page_matches_its_record(text):
    d = DATA["sympy"]
    c = next(c for c in d["commits"] if 29323 in c["prs"] and "failing" in c)
    ran = sorted(d["test_paths"][i] for ids in c["picked"].values() for i in ids)
    card = HOME[HOME.index('class="check-card"'):HOME.index("</figure>")].replace("<wbr>", "")
    assert re.findall(r"<code>(.*?)</code><span class=\"chip ran\">", card) == ran
    assert f"Run <b>{len(ran)}</b> of <b>{c['test_files']}</b> test files" in card and ">Example<" in card
    assert f"{c['test_files'] - len(ran)} other test files" in card
    caught = re.search(r'class="found">.*?<code>(.*?)</code>.*?caught the failure', card).group(1)
    assert [t.split("::")[0] for t in c["failing"]] == [caught]


def test_the_claims_about_the_baselines_hold():
    s, r = (DATA[n]["results"]["heldout"] for n in ("sympy", "rich"))
    assert s["path2"]["caught"] == 2 and round(s["random30"]["caught"]) == 1        # half; about 1 of the 4
    assert r["path1"]["caught"] == 4 and r["path1"]["saved"] > r["s1"]["saved"]     # the simpler rule wins on rich
    assert s["d1"]["caught"] == s["s1"]["caught"] and s["d1"]["saved"] > s["s1"]["saved"]
    assert s["path2"]["saved"] > s["path1"]["saved"] and r["path1"]["saved"] > r["path2"]["saved"]  # best levels shown


def test_every_reason_in_the_data_has_plain_words():
    reasons = {c["reason"] for d in DATA.values() for c in d["commits"] if c["mode"] == "full"}
    rules = {k for d in DATA.values() for c in d["commits"] for k in c["picked"]}
    assert all(f'"{x}":' in JS for x in reasons | rules)


def test_links_and_files_exist(page):
    ids = {a["id"] for _, a in page.tags if "id" in a}
    for tag, a in page.tags:
        for url in filter(None, (a.get("href"), a.get("src"), a.get("srcset"))):
            if url.startswith("#"):
                assert url[1:] in ids, url
            elif m := BLOB.match(url):
                assert (ROOT / m.group(1)).exists(), url
            elif not url.startswith(("https://", "data:")):
                assert (SITE / url).is_file(), url


def test_nothing_is_loaded_from_another_site(page):
    for tag, a in page.tags:
        if tag in ("script", "img", "source", "iframe") or (tag == "link" and a.get("rel") == "stylesheet"):
            assert not re.match(r"(https?:)?//", a.get("src") or a.get("srcset") or a.get("href")), a
    assert "@import" not in CSS and "http" not in CSS
    for url in re.findall(r"url\(\"?([^\")]+)", CSS):
        assert (SITE / url).is_file(), url
    assert "http" not in re.findall(r"fetch\((.*?)\)", JS)[0]
    policy = next(a["content"] for t, a in page.tags if a.get("http-equiv") == "Content-Security-Policy")
    assert "default-src 'none'" in policy and "unsafe" not in policy


def test_untrusted_text_is_never_treated_as_html():
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\b|new Function|DOMParser", JS)


def test_every_page_has_the_same_tabs_and_marks_its_own():
    navs = {}
    for name, html in PAGES.items():
        nav = re.search(r"<nav.*?</nav>", html, re.S).group(0)
        assert re.findall(r'href="([^"]+)" aria-current="page"', nav) == [name]
        navs[name] = nav.replace(' aria-current="page"', "")
        assert html.count("<h1") == 1
    assert len(set(navs.values())) == 1
    assert set(PAGES) <= set(re.findall(r'href="([^"]+)"', navs["index.html"]))


def test_the_commit_count_on_the_home_page(text):
    assert f"{sum(len(d['commits']) for d in DATA.values())} real commits" in text


def test_the_page_says_the_explorer_is_development_data(text):
    assert all(d["explorer_split"] == "dev" for d in DATA.values())
    assert "the rules were tuned on this set" in words("explore.html") and "from the set it was tuned on" in text


def test_text_colours_meet_wcag_aa_on_their_backgrounds():
    tokens = dict(re.findall(r"--([\w-]+): (#[0-9A-F]{6});", CSS))

    def light(name):
        v = [int(tokens[name][i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in v)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    pages = ("background", "surface", "surface-tint")
    pairs = [(t, b) for t in ("text", "muted", "primary", "primary-hover", "accent", "success", "danger") for b in pages]
    pairs += [("text", "primary-soft"), ("primary-hover", "primary-soft"), ("accent", "accent-soft"),
              ("surface", "primary"), ("surface", "primary-hover")]
    for pair in pairs:
        lo, hi = sorted(map(light, pair))
        assert (hi + 0.05) / (lo + 0.05) >= 4.5, pair
    assert set(re.findall(r"#[0-9a-fA-F]{3,8}\b", CSS)) == set(tokens.values())     # no stray colours


def test_link_previews_point_at_real_files(page):
    base = "https://sahilsamant01.github.io/mergeguard/"
    og = {a["property"]: a["content"] for t, a in page.tags if t == "meta" and "property" in a}
    assert og["og:title"] and og["og:description"]
    assert (SITE / og["og:image"].removeprefix(base)).is_file()
    assert (SITE / (og["og:url"].removeprefix(base) or "index.html")).is_file()
