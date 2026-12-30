"""Read revision trees and compare exact native bodies on a disposable release."""
import base64
import json
import os
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from fixtures import grant_document_reader

base = os.environ["DOE_TEST_URL"].rstrip("/")
admin, member = os.environ["DOE_ADMIN_USER"], os.environ["DOE_TEST_USER"]
database = "history-" + uuid4().hex
doc = "field/雪+#?%"
dburl = base + "/" + database
url = dburl + "/" + quote(doc, safe="")
entry = base + "/_utils/v2/?" + urlencode({"db": database, "doc": doc})
notes = url + "?conflicts=true&deleted_conflicts=true&revs_info=true"
evidence = Path(os.environ["DOE_SCREENSHOTS"])
evidence.mkdir(parents=True, exist_ok=True)


def seed(f):
    root = f.put(url, headers={"Content-Type": "application/json"},
                 data='{"original":true,"_access":{"tag":1,"tag":9007199254740993}}').json()["rev"]
    stored = f.get(url + "?rev=" + root).text()
    assert '"_access"' in stored and "9007199254740993" in stored
    print("Native historical _access member occurrences:", stored.count('"tag"'))
    children = []
    for digit, gone, large, payload in [("e", False, 9007199254740993, b"left\0"),
                                       ("a", False, -9007199254740993, b"right\xff"),
                                       ("c", True, 0, b"")]:
        suffix = "archived.id" if digit == "a" else digit * 32
        rev = "2-" + suffix
        body = {"_id": doc, "_rev": rev, "_revisions": {"start": 2, "ids": [suffix, root.split("-")[1]]},
                "reading": {"ordered": [large, None]}, "branch-" + digit: True}
        if gone:
            body["_deleted"] = True
        else:
            body["_attachments"] = {"reading.html": {"content_type": "text/html",
                                                    "data": base64.b64encode(payload).decode()}}
        children.append(body)
    assert f.post(dburl + "/_bulk_docs", data={"new_edits": False, "docs": children}).ok
    meta = f.get(notes).json()
    winner, other, deleted = meta["_rev"], meta["_conflicts"][0], meta["_deleted_conflicts"][0]
    assert (winner, other, deleted) == tuple(row["_rev"] for row in children)
    assert meta["_revs_info"] == [{"rev": winner, "status": "available"}, {"rev": root, "status": "available"}]
    assert f.get(url + "?rev=" + deleted).json()["_deleted"] is True
    for rev, data in [(winner, b"left\0"), (other, b"right\xff")]:
        assert f.get(url + "/reading.html?rev=" + rev).body() == data
    return winner, other, deleted, root


def exercise(browser, fixture, revisions):
    winner, other, deleted, root = revisions
    page = browser.new_page(viewport={"width": 1440, "height": 880})
    panel = page.locator("#revisions")
    g = lambda key: page.locator("#rev-" + key)
    page.add_init_script("addEventListener('pageshow', e => {window.restoredPage = e.persisted})")
    requests = []
    page.on("request", lambda r: requests.append((r.method, r.url)))
    def login(who):
        secret = os.environ["DOE_TEST_PASSWORD" if who == member else "DOE_ADMIN_PASSWORD"]
        assert page.request.post(base + "/_session", data={"name": who, "password": secret}).ok

    def open_panel():
        page.goto(entry)
        expect(panel.locator("summary")).to_be_visible()
        panel.locator("summary").press("Enter")
        expect(g("inventory")).to_contain_text("4 of 4")

    def compare(right):
        g("left").select_option(winner)
        g("right").select_option(right)
        g("compare").press("Enter")
        expect(g("result")).to_be_visible()
        expect(g("right-title")).to_contain_text(right)

    def select_field(label):
        g("field").select_option(label=label)
        expect(g("status")).to_have_text("Read-only snapshot.")

    login(member)
    open_panel()
    snapshot = fixture.get(notes).json()
    for malformed in [{"_conflicts": other}, {"_deleted_conflicts": None}, {"_conflicts": ["bad"]},
                      {"_revs_info": {}}, {"_revs_info": []}, {"_revs_info": [{"rev": winner, "status": "invented"}]},
                      {"_revs_info": snapshot["_revs_info"] + [{"rev": root, "status": "missing"}]},
                      {"_deleted_conflicts": [other]}]:
        page.route(notes, lambda r: r.fulfill(json={**snapshot, **malformed}), times=1)
        g("refresh").click()
        expect(g("status")).to_contain_text("Refresh the list")
        expect(g("choices")).to_be_hidden()
        expect(g("inventory")).to_be_empty()
    for history in [None, [snapshot["_revs_info"][0], {"rev": "0-skipped", "status": "missing"}],
                    [snapshot["_revs_info"][0], {"rev": "2-peer", "status": "deleted"}]]:
        wire = {k: v for k, v in snapshot.items() if k != "_revs_info"}
        if history is not None:
            wire["_revs_info"] = history
        page.route(notes, lambda r: r.fulfill(json=wire), times=1)
        g("refresh").click()
        expect(g("status")).to_contain_text("Refresh the list")
        expect(g("choices")).to_be_hidden()
    g("refresh").click()
    expect(g("inventory")).to_contain_text("4 of 4")
    opts = g("right").locator("option").all_text_contents()
    assert any("Live conflict" in o for o in opts) and any("Deleted leaf" in o for o in opts)
    assert any(root in o and "available" in o for o in opts)
    compare(other)
    for side, rev in [("left", winner), ("right", other)]:
        assert g(side + "-json").text_content() == fixture.get(url + "?rev=" + rev).text()
    select_field('Changed · "reading"')
    assert g("left-json").text_content() == '{"ordered":[9007199254740993,null]}'
    assert g("right-json").text_content() == '{"ordered":[-9007199254740993,null]}'
    panel.screenshot(path=evidence / "revisions-desktop.png")
    select_field('Left only · "branch-e"')
    expect(g("right-json")).to_have_text("(field absent)")
    select_field('Changed · "_attachments"')
    for side, length in [("left", 5), ("right", 6)]:
        stub = json.loads(g(side + "-json").text_content())["reading.html"]
        assert stub["length"] == length and stub["stub"] and "data" not in stub
    compare(deleted)
    expect(g("right-json")).to_contain_text('"_deleted":true')
    compare(root)
    expect(g("right-json")).to_contain_text('"original":true')

    # CouchDB may normalize repeated names on write. Preserve every occurrence
    # if a revision GET returns them, and preserve the precise text in raw mode.
    native = fixture.get(url + "?rev=" + other).text()
    repeated = native.rstrip().removesuffix("}") + ', "repeat": 1, "repeat": 9007199254740993}\n'
    page.route(url + "?rev=" + other, lambda route: route.fulfill(content_type="application/json", body=repeated), times=1)
    compare(other)
    assert g("right-json").text_content() == repeated
    select_field('Right only · "repeat" #2')
    expect(g("right-json")).to_have_text("9007199254740993")
    page.set_viewport_size({"width": 360, "height": 740})
    page.emulate_media(color_scheme="dark")
    g("right-json").focus()
    expect(g("right-json")).to_be_focused()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    panel.screenshot(path=evidence / "revisions-mobile.png")

    # Hold one completed native response, close the panel, then release its bytes.
    page.evaluate("""endpoint => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (response.url === endpoint) {
          window.fetch = original;
          const bytes = await response.arrayBuffer();
          return new Response(new ReadableStream({start(stream) {
            window.held = {signal: args[1].signal, release() {stream.enqueue(new Uint8Array(bytes)); stream.close();}};
          }}));
        }
        return response;
      };
      const b = document.querySelector('#rev-compare'), fn = b.onclick;
      b.onclick = () => { b.onclick = fn; window.finished = fn(); };
    }""", url + "?rev=" + other)
    g("compare").press("Enter")
    page.wait_for_function("Boolean(window.held)")
    panel.locator("summary").press("Enter")
    page.wait_for_function("window.held.signal.aborted")
    page.evaluate("async () => {window.held.release(); await window.finished}")
    expect(g("result")).to_be_hidden()
    expect(g("left-json")).to_be_empty()
    open_panel()

    compare(other)
    page.goto(base + "/_utils/v2/")
    login(admin)
    page.go_back()
    expect(panel).to_be_visible()
    assert not panel.evaluate("p => p.open")
    expect(g("left-json")).to_be_empty()
    print("history restoration from BFCache:", page.evaluate("window.restoredPage"))
    login(member)
    open_panel()

    # Changing a grant/cookie during comparison clears both bodies.
    def switch_account(route):
        response = route.fetch(max_redirects=0)
        login(admin)
        route.fulfill(response=response)
    page.route(notes, switch_account, times=1)
    g("compare").press("Enter")
    expect(page.locator("#account-status")).to_contain_text("account changed")
    expect(g("right-json")).to_be_empty()
    login(member)
    open_panel()
    page.route(url + "?rev=" + other, lambda r: r.fulfill(body=b" " * (256 * 1024 + 1)), times=1)
    g("compare").press("Enter")
    expect(g("status")).to_contain_text("256 KiB")
    expect(g("left-json")).to_be_empty()

    grant = grant_document_reader(fixture, base, database, member)
    try:
        assert fixture.put(dburl + "/_security", data={"members": {"names": ["other"]}}).ok
        open_panel()
        compare(other)
        assert g("right-json").text_content() == fixture.get(url + "?rev=" + other).text()
        # Compact a non-leaf after discovery. A missing body does not display
        # either previous selection as a successful comparison.
        assert fixture.post(dburl + "/_compact", data={}).ok
        deadline = time.monotonic() + 45
        while fixture.get(url + "?rev=" + root).status != 404:
            assert time.monotonic() < deadline
            time.sleep(.2)
        g("right").select_option(root)
        g("compare").press("Enter")
        expect(g("status")).to_contain_text("HTTP 404")
        expect(g("left-json")).to_be_empty()
        g("refresh").click()
        expect(g("right").locator('option[value="' + root + '"]')).to_have_js_property("disabled", True)
        expect(g("right").locator('option[value="' + root + '"]')).to_contain_text("missing")
        compare(other)

        # A new losing leaf changes the inventory while keeping the same winner.
        def add_leaf(route):
            suffix = "1" * 32
            leaf = {"_id": doc, "_rev": "2-" + suffix, "extra": True,
                    "_revisions": {"start": 2, "ids": [suffix, root.split("-")[1]]}}
            assert fixture.post(dburl + "/_bulk_docs", data={"new_edits": False, "docs": [leaf]}).ok
            route.fulfill(response=route.fetch(max_redirects=0))
        page.route(notes, add_leaf, times=1)
        g("compare").press("Enter")
        expect(g("status")).to_contain_text("Revision history changed")
        expect(g("left-json")).to_be_empty()
        g("refresh").click()
        expect(g("inventory")).to_contain_text("5 of 5")
        compare(other)
    finally:
        assert fixture.delete(grant, headers={"X-Couch-Persist": "false"}).ok
    g("compare").press("Enter")
    expect(g("status")).to_contain_text("HTTP 403")
    expect(g("left-json")).to_be_empty()
    assert all(method == "GET" for method, path in requests)
    assert all("/reading.html" not in urlsplit(path).path and "attachments" not in parse_qs(urlsplit(path).query)
               for method, path in requests)
    page.close()


with sync_playwright() as runtime:
    fixture = runtime.request.new_context(http_credentials={"username": admin, "password": os.environ["DOE_ADMIN_PASSWORD"],
                                                          "origin": base, "send": "always"})
    assert fixture.put(dburl + "?q=1&n=1").ok
    try:
        assert fixture.put(dburl + "/_security", data={"members": {"names": [member]}}).ok
        revs = seed(fixture)
        with runtime.chromium.launch(executable_path=os.getenv("CHROMIUM")) as browser:
            exercise(browser, fixture, revs)
    finally:
        assert fixture.delete(dburl).ok
        fixture.dispose()
print("PASS exact native revisions, tombstone, compaction, additional-reader, stale cancellation, no UI writes")
