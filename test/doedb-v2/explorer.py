"""Exercise local-only exploration on a disposable standalone fork release."""
import json
import os
from pathlib import Path
from urllib.parse import quote, urlencode
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from fixtures import grant_document_reader

base = os.environ["DOE_TEST_URL"].rstrip("/")
db = "explore-" + uuid4().hex
api = base + "/" + db
doc = "north:sample/+雪"
member = os.environ["DOE_TEST_USER"]
key = 'snow/雪 "+<note>'
entry = base + "/_utils/v2/?" + urlencode({"db": db, "doc": doc})
native = {"_id": doc, "sample": {key: [9007199254740993, -9223372036854775808, "03", True, None, []]}}
shots = Path(os.environ["DOE_SCREENSHOTS"])


def exercise(page, fixture):
    panel = page.locator(".explorer")
    summary = panel.locator("summary")
    rows = panel.locator(".explorer-rows")
    path = panel.locator("h3")
    note = panel.locator(".explorer-note")
    raw = page.locator("#document-json")
    requests = []
    page.on("request", lambda request: requests.append(request.method))
    def login(who):
        assert page.request.post(base + "/_session", data={"name": os.environ["DOE_" + who + "_USER"],
                                 "password": os.environ["DOE_" + who + "_PASSWORD"]}).ok
    def open_at(url):
        page.goto(url)
        expect(raw).to_be_visible()
        page.wait_for_load_state("networkidle")
        summary.focus()
        summary.press("Enter")
        expect(path).to_be_visible()
    def enter(label):
        control = panel.get_by_role("button", name=label, exact=True)
        control.focus()
        control.press("Enter")
        expect(path).to_be_focused()

    def native_check(url, screenshot=False):
        open_at(url)
        before = len(requests)
        source = raw.text_content()
        enter('Open object "sample"')
        key_label = json.dumps(key, ensure_ascii=False)
        enter("Open array " + key_label)
        expect(panel.locator("note")).to_have_count(0)
        assert path.text_content().endswith('"sample" › ' + key_label)
        assert rows.locator("dd").all_text_contents()[:5] == ["9007199254740993", "-9223372036854775808", '"03"', "true", "null"]
        enter("Open array [5]")
        expect(note).to_have_text("Empty array.")
        panel.get_by_role("button", name="Up one level").press("Enter")
        expect(panel.get_by_role("button", name="Open array [5]")).to_be_focused()
        assert page.url == url and raw.text_content() == source and len(requests) == before
        if screenshot:
            shots.mkdir(parents=True, exist_ok=True)
            page.set_viewport_size({"width": 1160, "height": 800})
            panel.screenshot(path=shots / "explorer-desktop.png")
            page.set_viewport_size({"width": 360, "height": 740})
            page.emulate_media(color_scheme="dark")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            panel.screenshot(path=shots / "explorer-dark-360.png")
        summary.press("Space")
        expect(rows.locator("dt")).to_have_count(0)

    login("TEST")
    native_check(entry, True)
    native_check(entry + "&partition=north")
    login("ADMIN")
    native_check(entry)
    login("TEST")
    open_at(entry)
    enter('Open object "sample"')
    page.goto(base + "/_utils/v2/doe.svg")
    page.go_back(wait_until="commit")
    expect(summary).to_be_visible()
    expect(rows.locator("dt")).to_have_count(0)
    summary.click()
    if page.evaluate("window.explorerRestored"):
        expect(note).to_contain_text("Reload the document")
    print("Explorer history pageshow.persisted:", page.evaluate("window.explorerRestored"))

    # A controlled valid native-shaped reply retains values that the storage
    # engine may normalize, and repeated escaped names remain distinct.
    rev = fixture.get(api + "/" + quote(doc, safe="")).json()["_rev"]
    def controlled(extra, url=entry):
        body = '{"_id":' + json.dumps(doc) + ',"_rev":' + json.dumps(rev) + ',' + extra + '}'
        row = '{"id":' + json.dumps(doc) + ',"key":' + json.dumps(doc) + ',"value":{"rev":' + json.dumps(rev) + '},"doc":' + body + '}'
        # Hash-only navigation can reuse the prior BFCache document. Require
        # a fresh document request for every controlled payload.
        page.goto("about:blank")
        page.route(api + "/_all_docs?*include_docs=true*", lambda r: r.fulfill(
            content_type="application/json", body='{"rows":[' + row + ']}'), times=1)
        with page.expect_response(lambda r: "/_all_docs?" in r.url and "include_docs=true" in r.url):
            page.goto(url)
        expect(raw).to_contain_text('"sample"')
        summary.click()
    controlled('"sample":{"9":-0,"2":1.20e+02,"x":{"k":10},"' + r'\u0078' + '":{"k":20},"__proto__":null},"sample":false', entry+"#field=sample")
    expect(rows.locator("dt")).to_have_text(['"sample" (occurrence 1)', '"sample" (occurrence 2)'])
    enter('Open object "sample" (occurrence 1)')
    assert rows.locator("dt").all_text_contents() == ['"9"', '"2"', '"x" (occurrence 1)', '"x" (occurrence 2)', '"__proto__"']
    assert rows.locator("dd").all_text_contents()[:2] == ["-0", "1.20e+02"]
    enter('Open object "x" (occurrence 2)')
    expect(rows.locator("dd")).to_have_text(["20"])
    page.locator("#field").select_option(label="Entire document")
    expect(rows.locator("dt")).to_have_count(0)
    assert not panel.evaluate("e => e.open")

    deep = "[" * 20 + "1" + "]" * 20
    long_key = "k" * 95 + "🌲" + "end"
    long_text = "v" * 159 + "🌲" + "end"
    controlled('"sample":' + json.dumps(list(range(300))) + ',"deep":' + deep + ',' + json.dumps(long_key) + ':' + json.dumps(long_text))
    assert rows.locator("dt").last.text_content().startswith(json.dumps("k" * 95) + "…")
    assert rows.locator("dd").last.text_content() == json.dumps("v" * 159) + "… (string preview)"
    expect(rows).to_contain_text("(string preview)")
    enter('Open array "sample"')
    expect(rows.locator("dt")).to_have_count(16)
    expect(note).to_contain_text("first 256")
    for _ in range(15):
        panel.get_by_role("button", name="Next entries").press("Enter")
    expect(rows.locator("dt").last).to_have_text("[255]")
    expect(panel.get_by_role("button", name="Next entries")).to_be_hidden()
    panel.get_by_role("button", name="Previous entries").press("Enter")
    expect(rows.locator("dt").first).to_have_text("[224]")
    panel.get_by_role("button", name="Up one level").press("Enter")
    enter('Open array "deep"')
    for _ in range(14):
        enter("Open array [0]")
    expect(rows).to_contain_text("depth limit")
    expect(raw).to_contain_text("299")

    controlled('"sample":1,"wide":' + json.dumps("x" * 262145))
    expect(note).to_contain_text("exceeds the explorer limit")
    assert len(raw.text_content()) > 262145
    page.locator("#field").select_option("sample")
    summary.click()
    expect(rows.locator("dd")).to_have_text(["1"])

    grant = grant_document_reader(fixture, base, db, member)
    try:
        assert fixture.put(api + "/_security", data={"members":{"names":["unrelated"]}}).ok
        native_check(entry)
        page.goto(entry)
        expect(summary).to_be_visible()
        summary.click()
        enter('Open object "sample"')
        login("ADMIN")
        # An explicit native read detects the silent cookie change in the usual
        # workspace guard. Local exploration itself performs no identity lookup.
        page.locator("#revisions > summary").click()
        expect(page.locator("#account-status")).to_contain_text("workspace is closed")
        expect(panel).to_have_count(0)
    finally:
        assert fixture.delete(grant, headers={"X-Couch-Persist":"false"}).ok
    login("TEST")
    page.goto(entry)
    expect(page.locator("#detail-status")).to_contain_text("access")
    expect(panel).to_have_count(0)
    expect(raw).to_have_count(0)


with sync_playwright() as pw:
    f = pw.request.new_context(http_credentials={"username": os.environ["DOE_ADMIN_USER"],
        "password": os.environ["DOE_ADMIN_PASSWORD"], "origin": base, "send": "always"})
    assert f.put(api + "?q=1&n=1&partitioned=true").status == 201
    try:
        assert f.put(api + "/_security", data={"members":{"names":[member]}}).ok
        assert f.put(api + "/" + quote(doc, safe=""), data=native).status == 201
        with pw.chromium.launch(executable_path=os.getenv("CHROMIUM"), ignore_default_args=["--disable-back-forward-cache"]) as browser:
            page = browser.new_page()
            page.add_init_script("addEventListener('pageshow', e => window.explorerRestored = e.persisted)")
            exercise(page, f)
    finally:
        assert f.delete(api).ok
print("PASS local nested navigation, duplicate occurrences, exact primitives, limits, permissions, account retirement and responsive layout")
