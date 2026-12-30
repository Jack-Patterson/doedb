"""Verify native scoped reads through the packaged partition workspace."""
import json
import os
import re
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from fixtures import grant_document_reader

base = os.environ["DOE_TEST_URL"].rstrip("/")
db = "scope-" + uuid4().hex
ordinary = db + "-plain"
member = os.environ["DOE_TEST_USER"]
admin = os.environ["DOE_ADMIN_USER"]
part = "north+/% ?#雪"
second = "south"
doc = part + ":030/+?雪"
api = base + "/" + db
root = api + "/_partition/" + quote(part, safe="")
evidence = Path(os.environ["DOE_SCREENSHOTS"])
evidence.mkdir(parents=True, exist_ok=True)


def entry(database=db, **params):
    return base + "/_utils/v2/?" + urlencode({"db": database, **params})


def seed(f):
    for name in (db, ordinary):
        assert f.put(base + "/" + name + "?q=1&n=1" + ("&partitioned=true" if name == db else "")).ok
        assert f.put(base + "/" + name + "/_security", data={"members": {"names": [member]}}).ok
    docs = [{"_id": part + ":" + str(n).zfill(3), "value": 9007199254740993} for n in range(30)]
    docs.extend([{"_id": doc, "value": 9007199254740993}, {"_id": second + ":private", "value": 9007199254740993}])
    assert all(r.get("ok") for r in f.post(api + "/_bulk_docs", data={"docs": docs}).json())
    target = api + "/" + quote(doc, safe="")
    current = f.get(target).json()
    assert f.put(target, data={**current, "updated": True}).ok
    views = {"same/+": {"map": "function(d){emit(7, 'one');emit(7, 'two');}"}}
    for design, options in [("by/source", {}), ("global", {"partitioned": False})]:
        assert f.put(api + "/_design/" + quote(design, safe=""), data={"views": views, "options": options}).ok
    assert f.get(root).json()["doc_count"] == 31
    assert f.get(api + "/_partition/empty").json()["doc_count"] == 0


def exercise(page, f):
    def login(who):
        key = "DOE_TEST_PASSWORD" if who == member else "DOE_ADMIN_PASSWORD"
        assert page.request.post(base + "/_session", data={"name": who, "password": os.environ[key]}).ok

    login(member)
    ordered = ["order:" + chr(c) for c in (0xE000, 0x10000)]
    assert all(v["ok"] for v in f.post(api + "/_bulk_docs", data={"docs": [{"_id": i} for i in ordered]}).json())
    for scope in [{}, {"partition": "order"}]:
        address = api + ("/_partition/order" if scope else "") + "/_all_docs"
        assert [r["id"] for r in f.get(address, params={"startkey": json.dumps(ordered[0]), "limit": 2}).json()["rows"]] == ordered
        start = entry(**scope, **{"from": ordered[0]})
        page.goto(start)
        expect(page.locator("#results li").first).to_have_text(ordered[0])
        expect(page.locator("#results li").nth(1)).to_have_text(ordered[1])
        def row(i):
            return {"id": i, "key": i, "value": {"rev": "1-old"}}
        cases = [[row("order:a")], [row(ordered[1]), row(ordered[0])], [row(ordered[0])] * 2]
        cases += [[{**row(ordered[0]), "value": v}] for v in [{}, {"rev": "bad"}, {"rev": "1-old", "deleted": True}]]
        for bad in cases:
            page.route(address + "?*", lambda r: r.fulfill(json={"rows": bad}), times=1)
            page.reload()
            expect(page.locator("#status")).to_contain_text("Could not read" if scope else "could not complete")
            expect(page.locator("#results li")).to_have_count(0)
    page.goto(entry())
    page.locator("#db-info summary").press("Enter")
    selector = page.locator("#db-info").get_by_label("Open a partition by ID")
    selector.fill(part)
    selector.press("Enter")
    results = page.locator("#results")
    expect(page.locator("#partition-scope strong")).to_have_text("Partition · " + part)
    expect(results.locator("li")).to_have_count(30)
    assert all(row.startswith(part + ":") for row in results.locator("li").all_text_contents())
    requests = []
    page.on("request", lambda req: requests.append((req.method, req.url, req.post_data if req.url == root + "/_find" else None)))
    results.get_by_text("Next page").click()
    expect(results.locator("li")).to_have_count(1)
    results.get_by_text(doc).click()
    expect(page.locator("#document-json")).to_contain_text("9007199254740993")
    page.locator("#revisions summary").press("Enter")
    expect(page.locator("#rev-inventory")).to_contain_text("2 of 2")
    page.locator("#trail").get_by_text("Document list").click()
    assert parse_qs(urlsplit(page.url).query)["from"] == [doc]
    expect(results.locator("li")).to_have_count(1)
    page.go_back()
    expect(page.locator("#document-json")).to_contain_text(doc)
    assert parse_qs(urlsplit(page.url).query)["partition"] == [part]

    page.locator("#explain summary").press("Enter")
    editor = page.locator("#query")
    for invalid in ['{"selector":{}}', '{"selector":{},"limit":1000,"limit":2}']:
        editor.fill(invalid)
        page.locator("#run-query").press("Enter")
        expect(page.locator("#find-status")).to_contain_text("limit from 1 to 50")
    assert not any(method == "POST" for method, _, _ in requests)
    query = '{ "limit": 2, "selector": {"value":9007199254740993} }'
    editor.fill(query)
    page.locator("#run-query").press("Enter")
    matches = page.locator("#find-results li a")
    expect(matches).to_have_count(2)
    first = set(matches.all_text_contents())
    page.locator("#more-matches").click()
    expect(page.locator("#find-status")).to_contain_text("Page 2")
    assert first.isdisjoint(matches.all_text_contents())
    assert all(x.startswith(part + ":") for x in first.union(matches.all_text_contents()))
    assert all(parse_qs(urlsplit(x.get_attribute("href")).query)["partition"] == [part] for x in matches.all())
    sent = [body for method, url, body in requests if method == "POST" and url == root + "/_find"]
    assert sent[0] == query and "9007199254740993" in sent[1] and json.loads(sent[1])["bookmark"]
    page.route(root + "/_find", lambda r: r.fulfill(json={"docs": [{"_id": second + ":projection"}]}), times=1)
    page.locator("#run-query").click()
    expect(page.locator("#find-results pre")).to_contain_text(second + ":projection")
    expect(matches).to_have_count(0)
    page.locator("#plan").click()
    expect(page.locator("#plan-results")).to_contain_text(part)

    editor.fill('{"selector":{}, "limit":2, "partition":"south"}')
    with page.expect_response(lambda r: r.url == root + "/_find") as rejected:
        page.locator("#run-query").click()
    native = page.request.post(root + "/_find", data={"selector": {}, "limit": 2, "partition": second})
    assert rejected.value.status == native.status and native.status >= 400
    print("Conflicting partition query HTTP", native.status)
    expect(page.locator("#find-status")).to_contain_text("HTTP " + str(native.status))
    expect(matches).to_have_count(0)
    editor.fill(query)

    page.locator("#views > summary").press("Enter")
    page.locator("#discover-views").click()
    picker = page.locator("#named-view option")
    expect(picker).to_have_count(1)
    expect(picker).to_contain_text("by/source")
    page.locator("#view-key").fill("7")
    page.locator("#run-view").press("Enter")
    rows = page.locator("#view-results li")
    expect(rows).to_have_count(50)
    raw = page.locator("#view-results details pre").text_content()
    emitted = json.loads(raw)["rows"]
    assert all(row["id"].startswith(part + ":") for row in emitted)
    assert emitted[0]["id"] == emitted[1]["id"] and {row["value"] for row in emitted[:2]} == {"one", "two"}
    assert all(parse_qs(urlsplit(a.get_attribute("href")).query)["partition"] == [part]
               for a in rows.locator("a").all())
    assert not any(urlsplit(u).path in ["/" + db + "/" + op for op in ("_all_docs", "_find", "_explain")] or
                   ("/_view/" in u and not u.startswith(root + "/")) for _, u, _ in requests)
    assert all(m == "GET" or (m == "POST" and u in (root + "/_find", root + "/_explain")) for m, u, _ in requests)

    def change(partition):
        box = page.locator("#partition-scope input")
        box.fill(partition)
        box.press("Enter")

    # Switch scope while a completed server query is waiting to return to the UI.
    page.evaluate("""url => {
      const nativeFetch = window.fetch;
      window.fetch = async (path, options) => {
        const response = await nativeFetch(path, options);
        if (response.url !== url) return response;
        window.fetch = nativeFetch;
        window.queryHeld = true;
        window.addEventListener('pagehide', () =>
          sessionStorage.setItem('test-partition-abort', String(options.signal.aborted)));
        return new Promise(() => {});
      };
    }""", root + "/_find")
    page.locator("#run-query").click()
    page.wait_for_function("window.queryHeld")
    change(second)
    expect(results.locator("li")).to_have_text(["south:private"])
    expect(page.locator("#find-results")).to_be_empty()
    assert page.evaluate("sessionStorage.getItem('test-partition-abort')") == "true"
    page.screenshot(path=evidence / "partitions-desktop.png")
    page.set_viewport_size({"width": 360, "height": 740})
    page.emulate_media(color_scheme="dark")
    results.get_by_text("south:private").click()
    expect(page.locator("#document-json")).to_contain_text("south:private")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#partition-scope input").focus()
    expect(page.locator("#partition-scope input")).to_be_focused()
    page.screenshot(path=evidence / "partitions-mobile.png")

    page.get_by_role("link", name="All database documents").click()
    expect(page.locator("#partition-scope")).to_be_hidden()
    assert page.url == entry()
    page.locator("#db-info summary").press("Enter")
    selector.fill(second)
    selector.press("Enter")
    expect(results.locator("li")).to_have_text(["south:private"])
    change("empty")
    expect(page.locator("#status")).to_have_text("No live documents in this partition.")
    for args in [{"partition": "bad:id"}, {"partition": ".."}, {"partition": second, "doc": doc},
                 {"partition": second, "from": doc}]:
        page.goto(entry(**args))
        expect(page.locator("#status")).to_have_text(re.compile("nonempty|safely addressed|different partition"))
        expect(results).to_be_empty()
    page.goto(entry(partition=part, doc=part + ":absent"))
    expect(page.locator("#detail-status")).to_have_text("Document not found in this partition.")
    page.goto(entry(ordinary, partition=part))
    expect(page.locator("#status")).to_contain_text("HTTP 400")
    page.goto(entry(db + "-absent", partition=part))
    expect(page.locator("#status")).to_contain_text("HTTP 404")

    # Substitute a different valid same-origin session after a real scoped read.
    def switch(route):
        response = route.fetch(max_redirects=0)
        assert response.ok
        login(admin)
        route.fulfill(response=response)
    def cleared():
        expect(page.locator("main")).to_be_hidden()
        for id in ["results", "detail-results", "field", "rev-inventory", "rev-left", "rev-right",
                   "rev-left-json", "rev-right-json", "rev-field"]:
            expect(page.locator("#" + id)).to_be_empty()

    def open_doc():
        page.goto(entry(partition=part, doc=doc))
        expect(page.locator("#document-json")).to_contain_text(doc)
        expect(results.locator("li")).to_have_count(1)

    summary = page.locator("#revisions summary")
    revisions = api + "/" + quote(doc, safe="") + "?conflicts=true&deleted_conflicts=true&revs_info=true"
    open_doc()
    page.route(revisions, switch, times=1)
    summary.press("Enter")
    expect(page.get_by_text("The signed-in account changed.", exact=False)).to_be_visible()
    cleared()
    login(member)
    open_doc()
    summary.press("Enter")
    expect(page.locator("#rev-inventory")).to_contain_text("2 of 2")
    page.locator("#rev-compare").press("Enter")
    expect(page.locator("#rev-right-json")).to_contain_text(doc)
    page.route(base + "/_session", lambda r: r.fulfill(status=503), times=1)
    page.locator("#rev-refresh").click()
    expect(page.get_by_text("Could not verify the signed-in account.", exact=False)).to_be_visible()
    cleared()

    # Let the revision response complete only after an independent partition
    # read detects the account switch. Await the actual refresh callback.
    open_doc()
    summary.press("Enter")
    expect(page.locator("#rev-inventory")).to_contain_text("2 of 2")
    page.evaluate("""target => {
      const nativeFetch = window.fetch;
      window.fetch = async (path, options) => {
        const response = await nativeFetch(path, options);
        if (response.url !== target) return response;
        window.fetch = nativeFetch;
        const body = await response.text();
        window.heldSignal = options.signal;
        await new Promise(resolve => {window.releaseRevision = resolve});
        return new Response(body);
      };
      const refresh = document.querySelector('#rev-refresh');
      const read = refresh.onclick;
      refresh.onclick = () => { window.refreshDone = read(); };
    }""", revisions)
    page.locator("#rev-refresh").click()
    page.wait_for_function("Boolean(window.releaseRevision)")
    login(admin)
    page.locator("#explain summary").click()
    editor.fill(query)
    page.locator("#run-query").click()
    expect(page.get_by_text("The signed-in account changed.", exact=False)).to_be_visible()
    assert page.evaluate("window.heldSignal.aborted")
    page.evaluate("async () => {window.releaseRevision(); await window.refreshDone}")
    cleared()
    login(member)
    page.route(root + "/_all_docs?*", switch, times=1)
    page.goto(entry(partition=part))
    expect(page.get_by_text("The signed-in account changed.", exact=False)).to_be_visible()
    expect(results).to_be_empty()
    page.goto(entry(partition=second))
    expect(results.locator("li")).to_have_text(["south:private"])
    login(member)
    # Initial verification failures expose sign-in without reading scoped data.
    assert page.request.delete(base + "/_session").ok
    before = len(requests)
    page.route(base + "/_session", lambda r: r.fulfill(status=401), times=1)
    location = entry(partition=part, doc=doc) + "#field=value"
    page.goto(location)
    form = page.locator("#signin")
    expect(form).to_be_visible()
    expect(form.get_by_role("link", name="Sign in through the classic interface")).to_be_visible()
    assert not any(url.startswith(root) for _, url, _ in requests[before:])
    form.get_by_label("Username").fill(member)
    form.get_by_label("Password", exact=True).fill(os.environ["DOE_TEST_PASSWORD"])
    form.get_by_role("button", name="Sign in", exact=True).click()
    expect(page.locator("#document-json")).to_contain_text("9007199254740993")
    assert page.url == location

    grant = grant_document_reader(f, base, db, member)
    try:
        assert f.put(api + "/_security", data={"members": {"names": ["another-member"]}}).ok
        assert page.request.get(api + "/" + quote(doc, safe="")).ok
        assert page.request.get(root).status == 403
        page.goto(entry(partition=part, doc=doc))
        expect(page.locator("#status")).to_contain_text("HTTP 403")
        expect(results).to_be_empty()
        expect(page.locator("#detail-results")).to_be_empty()
    finally:
        assert f.delete(grant, headers={"X-Couch-Persist": "false"}).ok


with sync_playwright() as runtime:
    fixture = runtime.request.new_context(http_credentials={"username": admin, "password": os.environ["DOE_ADMIN_PASSWORD"],
                                                          "origin": base, "send": "always"})
    try:
        seed(fixture)
        with runtime.chromium.launch(executable_path=os.getenv("CHROMIUM")) as browser:
            exercise(browser.new_page(viewport={"width": 1160, "height": 780}), fixture)
    finally:
        for database in (db, ordinary):
            fixture.delete(base + "/" + database)
        fixture.dispose()
print("PASS partition metadata, scoped paging and inspector, Mango, views, identity change, native denials, and mobile")
