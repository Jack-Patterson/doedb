"""Native revision-checked JavaScript view management with disposable accounts."""
import json
import os
from pathlib import Path
from urllib.parse import quote, urlencode
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from fixtures import grant_document_reader

base = os.environ["DOE_TEST_URL"].rstrip("/")
admin, member = os.environ["DOE_ADMIN_USER"], os.environ["DOE_TEST_USER"]
database = "manage-views-" + uuid4().hex
dburl = base + "/" + database
entry = base + "/_utils/v2/?" + urlencode({"db": database})
design, view = "native/測+#?%", "by/field +#?% α"
idurl = lambda d: dburl + "/_design/" + quote(d, safe="")
url = idurl(design)
map1 = "function(doc) { if (doc.reading) emit(doc._id, doc.reading); }"
map2 = "function(doc) { if (doc.reading) emit(doc._id, doc.reading * 2); }"
evidence = Path(os.environ["DOE_SCREENSHOTS"])
evidence.mkdir(parents=True, exist_ok=True)


def login(page, user):
    password = os.environ["DOE_ADMIN_PASSWORD" if user == admin else "DOE_TEST_PASSWORD"]
    assert page.request.post(base + "/_session", data={"name": user, "password": password}).ok


def exercise(browser, f):
    page = browser.new_page(viewport={"width": 1200, "height": 880})
    page.add_init_script("addEventListener('pageshow', event => {window.viewRestored = event.persisted})")
    get = lambda key: page.locator("#ve-" + key)
    status = get("status")
    puts = []
    page.on("request", lambda r: puts.append(r.url) if r.method == "PUT" else None)

    def enter():
        page.goto(entry)
        page.locator("#views > summary").click()
        get("panel").locator("summary").click()

    def read(d, v, loaded=True):
        get("design").fill(d)
        get("name").fill(v)
        get("load").click()
        if loaded:
            expect(get("map")).to_be_editable()

    def review(code, reducer=""):
        get("map").fill(code)
        get("reduce").select_option(reducer)
        get("review").press("Enter")
        expect(get("confirm")).to_be_visible()
        expect(get("back")).to_be_focused()

    def send(endpoint):
        with page.expect_response(lambda r: r.url == endpoint and r.request.method == "PUT") as response:
            get("confirm").click()
        return response.value.status

    def execute(expected):
        page.locator("#discover-views").click()
        page.locator("#named-view").select_option(label="_design/" + design + " · " + view)
        page.locator("#run-view").click()
        expect(page.locator("#view-results li")).to_have_count(1)
        expect(page.locator("#view-results li pre")).to_contain_text('"value": ' + str(expected))

    login(page, admin)
    enter()
    read(design, view)
    expect(status).to_contain_text("New design")
    review(map1, "_sum")
    get("back").click()
    assert puts == []
    review(map1, "_sum")
    get("panel").screenshot(path=evidence / "manage-view-desktop.png")
    assert send(url) == 201
    expect(status).to_contain_text("Saved")
    execute(9)
    body = f.get(url).json()
    assert body["views"][view] == {"map": map1, "reduce": "_sum"}
    sibling = {"map": "function(d){emit(d._id, 1);}", "reduce": "_count"}
    body.update(custom={"z": [9007199254740993, -9007199254740993], "2": None}, options={"partitioned": False})
    body["views"]["sibling"] = sibling
    assert f.put(url, data=body).ok
    original = f.get(url).json()
    page.locator("#edit-selected-view").click()
    expect(get("map")).to_have_value(map1)
    expect(status).to_contain_text("database-wide")
    review(map2, "_count")
    expect(status).to_contain_text(original["_rev"])
    page.set_viewport_size({"width": 360, "height": 740})
    page.emulate_media(color_scheme="dark")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    get("panel").screenshot(path=evidence / "manage-view-mobile.png")
    # A concurrent sibling edit invalidates this exact review. Never overwrite it.
    original["views"]["sibling"]["reduce"] = "_sum"
    assert f.put(url, data=original).ok
    assert send(url) == 409
    expect(status).to_contain_text("409")
    expect(get("map")).to_have_value(map2)
    get("load").click()
    expect(get("current")).to_contain_text(map1)
    get("accept").click()
    expect(get("map")).to_have_value(map1)
    review(map2, "_count")
    assert send(url) == 201
    expect(status).to_contain_text("Saved")
    execute(18)
    after = f.get(url).json()
    assert after["views"] == {**original["views"], view: {"map": map2, "reduce": "_count"}}
    assert {k: v for k, v in after.items() if k not in ("_rev", "views")} == {
        k: v for k, v in original.items() if k not in ("_rev", "views")}

    # Textarea values use LF, even when the stored function uses CRLF or CR.
    lines_url = idurl("line-endings")
    normalized = "function(doc) {\n  emit(doc._id, 1);\n}"
    sources = {"crlf": normalized.replace("\n", "\r\n"), "cr": normalized.replace("\n", "\r")}
    assert f.put(lines_url, data={"views": {v: {"map": code} for v, code in sources.items()}}).ok
    for v, source in sources.items():
        before = f.get(lines_url).json()
        assert before["views"][v]["map"] == source
        count = len(puts)
        read("line-endings", v)
        assert get("map").input_value() == normalized
        get("review").press("Enter")
        expect(status).to_contain_text("Enter a changed definition")
        expect(get("confirm")).to_be_hidden()
        assert len(puts) == count and f.get(lines_url).json() == before

        get("reduce").select_option("_sum")
        get("review").press("Enter")
        assert send(lines_url) == 201
        expect(status).to_contain_text("Saved")
        assert f.get(lines_url).json()["views"][v] == {"map": source, "reduce": "_sum"}

        read("line-endings", v)
        edited = normalized.replace("emit(doc._id, 1)", "emit(doc._id, 2)")
        review(edited, "_sum")
        assert send(lines_url) == 201
        expect(status).to_contain_text("Saved")
        assert f.get(lines_url).json()["views"][v] == {"map": edited, "reduce": "_sum"}
        assert puts[count:] == [lines_url, lines_url]

    for wrong in ["same", "generation"]:
        before = f.get(lines_url).json()["_rev"]
        count = len(puts)
        read("line-endings", "crlf")
        code = normalized + " //" + wrong
        review(code)
        def wrong_ack(route):
            result = route.fetch(max_redirects=0)
            assert result.status == 201
            rev = before if wrong == "same" else "1-other"
            route.fulfill(response=result, headers={**result.headers, "etag": '"' + rev + '"'},
                          json={**result.json(), "rev": rev})
        page.route(lines_url, wrong_ack, times=1)
        assert send(lines_url) == 201
        expect(status).to_contain_text("Outcome unconfirmed")
        enter()
        expect(get("load")).to_have_text("Read current definition")
        get("load").click()
        expect(get("current")).to_contain_text(code)
        get("accept").click()
        get("reset").click()
        assert puts[count:] == [lines_url] and f.get(lines_url).json()["_rev"] != before

    # A held, committed acknowledgement arrives with a different signed-in caller.
    changed = "added-view"
    read(design, changed)
    review(map1)
    count = len(puts)

    def lost(route):
        result = route.fetch(max_redirects=0)
        assert result.status == 201
        login(page, member)
        route.fulfill(status=504, content_type="application/json", body='{"error":"timeout"}')

    page.route(url, lost, times=1)
    assert send(url) == 504
    expect(page.locator("#account-status")).to_contain_text("account changed")
    assert len(puts) == count + 1
    assert f.get(url).json()["views"][changed] == {"map": map1}
    enter()
    expect(get("design")).to_be_editable()
    expect(status).to_be_empty()
    login(page, admin)
    enter()
    expect(get("design")).to_have_value(design)
    expect(get("name")).to_have_value(changed)
    expect(get("confirm")).to_be_hidden()
    get("load").click()
    expect(get("current")).to_contain_text(map1)
    get("accept").click()
    expect(get("map")).to_be_editable()
    assert len(puts) == count + 1

    # A real commit with an ambiguous 500 under the same caller keeps the
    # draft locked through reload. Reconciliation reads the committed value.
    review(map2)
    def ambiguous(route):
        assert route.fetch(max_redirects=0).status == 201
        route.fulfill(status=500, content_type="application/json", body='{"error":"timeout"}')
    page.route(url, ambiguous, times=1)
    assert send(url) == 500
    expect(status).to_contain_text("Outcome unconfirmed (HTTP 500)")
    assert len(puts) == count + 2
    expect(get("review")).to_be_hidden()
    enter()
    # Returning to this untouched recovery page must retain the receipt as well.
    page.goto(base + "/_utils/v2/")
    page.go_back(wait_until="commit")
    view_panel = page.locator("#views")
    if not view_panel.evaluate("el => el.open"):
        page.locator("#views > summary").click()
    if not get("panel").evaluate("el => el.open"):
        get("panel").locator("summary").click()
    expect(get("load")).to_have_text("Read current definition")
    print("Pending view review history pageshow.persisted:", page.evaluate("window.viewRestored"))
    expect(get("review")).to_be_hidden()
    get("load").click()
    expect(get("current")).to_contain_text(map2)
    get("accept").click()
    expect(get("map")).to_have_value(map2)
    assert len(puts) == count + 2
    count = len(puts)

    # A partner's cookie changes before confirming. No guarded mutation leaves.
    review(map1)
    login(page, member)
    get("confirm").click()
    expect(page.locator("#account-status")).to_contain_text("account changed")
    assert len(puts) == count
    enter()
    read(design, changed)
    before_denial = f.get(url).json()
    review(map1)
    denied = send(url)
    assert denied == 403
    expect(status).to_contain_text("View change rejected (HTTP 403). You are not a db or server admin.")
    expect(get("confirm")).to_be_hidden()
    assert f.get(url).json() == before_denial
    print("Native member design PUT:", denied)

    # An additional reader can read an ordinary document, but native design
    # routes retain their own authorization and the same revision remains.
    grant = grant_document_reader(f, base, database, member)
    try:
        assert f.put(dburl + "/_security", data={"members": {"names": ["another-member"]}}).ok
        assert page.request.get(dburl + "/north:item").status == 200
        read_code = page.request.get(url).status
        put_code = page.request.put(url, data=after).status
        assert read_code in (401, 403) and put_code in (401, 403)
        enter()
        if get("design").is_editable():
            read(design, view, loaded=False)
        else:
            get("load").click()
        expect(status).to_contain_text(str(read_code))
        expect(get("confirm")).to_be_hidden()
        assert f.get(url).json() == before_denial
        print("Standalone reader native design GET / PUT:", read_code, put_code)
    finally:
        assert f.delete(grant, headers={"X-Couch-Persist": "false"}).ok
    page.close()


def shape_checks(browser, f):
    page = browser.new_page()
    login(page, admin)
    page.goto(entry)
    page.locator("#views > summary").click()
    page.locator("#ve-panel > summary").click()
    design_url = idurl("unusual")
    assert f.put(design_url, data={"language": "query", "views": {}}).ok
    page.locator("#ve-design").fill("unusual")
    page.locator("#ve-name").fill("chart")
    hit = []
    page.on("request", lambda r: hit.append(r.url) if r.method == "PUT" else None)

    def rejected():
        page.locator("#ve-load").click()
        expect(page.locator("#ve-status")).to_contain_text("Unsupported")
        expect(page.locator("#ve-review")).to_be_hidden()

    rejected()
    # The native parser may normalize duplicates. Control this read only.
    native = f.get(design_url).json()
    for suffix in ['"x":{"a":1,"a":2},"views":{}', '"views":{"chart":{"map":[]}}',
                   '"views":{"chart":{"map":"function(d){}","reduce":"function(){return 1;}"}}']:
        wire = '{"_id":"_design/unusual","_rev":' + json.dumps(native["_rev"]) + ',' + suffix + '}'
        page.route(design_url + "?*", lambda r: r.fulfill(content_type="application/json", body=wire), times=1)
        rejected()
    # These native designs can be read, but cannot be edited in this panel.
    attached = idurl("attached")
    assert f.put(attached, data={"views": {"chart": {"map": map1}},
                                 "_attachments": {"note.txt": {"content_type": "text/plain", "data": "b2s="}}}).ok
    assert f.get(attached).json()["_attachments"]["note.txt"]["stub"]
    leaves = [{"_id": "_design/branched", "_rev": "1-" + digit * 32, "views": {"chart": {"map": source}}}
              for digit, source in [("a", map1), ("b", map2)]]
    assert f.post(dburl + "/_bulk_docs", data={"new_edits": False, "docs": leaves}).ok
    assert len(f.get(idurl("branched") + "?conflicts=true").json()["_conflicts"]) == 1
    page.locator("#ve-design").fill("attached")
    page.locator("#ve-load").click()
    expect(page.locator("#ve-remove")).to_be_visible()
    expect(page.locator("#ve-review")).to_be_hidden()
    expect(page.locator("#ve-map")).to_have_attribute("readonly", "")
    page.locator("#ve-reset").click()
    page.locator("#ve-design").fill("branched")
    page.locator("#ve-name").fill("chart")
    rejected()
    assert not hit
    page.close()


def partition_check(browser, f):
    page = browser.new_page()
    login(page, admin)
    page.goto(entry + "&partition=north")
    page.locator("#views > summary").click()
    expect(page.locator("#ve-panel")).to_be_hidden()
    page.goto(entry)
    page.locator("#views > summary").click()
    page.locator("#ve-panel > summary").click()
    page.locator("#ve-design").fill("inherited")
    page.locator("#ve-name").fill("values")
    page.locator("#ve-load").click()
    page.locator("#ve-map").fill(map1)
    page.locator("#ve-review").click()
    expect(page.locator("#ve-status")).to_contain_text("inherits database partition setting")
    page.locator("#ve-confirm").click()
    expect(page.locator("#ve-status")).to_contain_text("Saved")
    view_path = "/_design/inherited/_view/values"
    assert f.get(dburl + view_path).status == 400
    assert [r["id"] for r in f.get(dburl + "/_partition/north" + view_path).json()["rows"]] == ["north:item"]
    page.close()


with sync_playwright() as runtime:
    f = runtime.request.new_context(http_credentials={"username": admin, "password": os.environ["DOE_ADMIN_PASSWORD"],
                                                     "origin": base, "send": "always"})
    assert f.put(dburl + "?q=1&n=1").ok
    try:
        assert f.put(dburl + "/_security", data={"members": {"names": [member]}}).ok
        assert f.put(dburl + "/north:item", data={"reading": 9}).ok
        with runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"),
                                     ignore_default_args=["--disable-back-forward-cache"]) as browser:
            exercise(browser, f)
            shape_checks(browser, f)
    finally:
        assert f.delete(dburl).ok
    assert f.put(dburl + "?q=1&n=1&partitioned=true").ok
    try:
        assert f.put(dburl + "/north:item", data={"reading": 9}).ok
        with runtime.chromium.launch(executable_path=os.getenv("CHROMIUM")) as browser:
            partition_check(browser, f)
    finally:
        assert f.delete(dburl).ok
        f.dispose()
print("PASS native design create/edit, precise sibling preservation, conflict and caller recovery, permissions and scope")
