"""Exercise revision-bound attachment operations on an isolated fork release."""
import base64
import os
from pathlib import Path
from urllib.parse import quote, urlencode
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from fixtures import grant_document_reader

base = os.environ["DOE_TEST_URL"].rstrip("/")
admin, member = os.environ["DOE_ADMIN_USER"], os.environ["DOE_TEST_USER"]
db = "attachment-" + uuid4().hex
doc = "field/one +#?雪"
name = "report/é +#?%.bin"
sibling = "sibling.bin"
binary = bytes(range(256)) + b"\0\xff"
encode = lambda text: quote(text, safe="")
dburl = base + "/" + encode(db)
docurl = dburl + "/" + encode(doc)
att = lambda filename: docurl + "/" + encode(filename)
entry = base + "/_utils/v2/?" + urlencode({"db": db, "doc": doc})
evidence = Path(os.environ["DOE_SCREENSHOTS"])
evidence.mkdir(parents=True, exist_ok=True)


def exercise(browser, fixture):
    page = browser.new_page(viewport={"width": 1180, "height": 820})
    panel = page.locator("#attachments")
    get = lambda name: panel.locator("#attachment-" + name)
    status = get("status")
    writes = []
    page.on("request", lambda r: writes.append((r.method, r.url)) if r.method in ("PUT", "DELETE") else None)
    current = lambda: fixture.get(docurl).json()
    rev = lambda: current()["_rev"]
    def login(who):
        password = os.environ["DOE_TEST_PASSWORD" if who == member else "DOE_ADMIN_PASSWORD"]
        assert page.request.post(base + "/_session", data={"name": who, "password": password}).ok

    def open_panel():
        page.goto(entry)
        expect(panel.locator("summary")).to_be_visible()
        panel.locator("summary").press("Enter")
        expect(get("revision")).to_have_text("Revision " + rev())

    def choose(filename, payload):
        get("file").set_input_files({"name": filename, "mimeType": "application/octet-stream", "buffer": payload})

    def review(action, target):
        get(action).press("Enter")
        expect(get("question")).to_contain_text(target)
        expect(get("question")).to_contain_text(rev())
        expect(get("cancel")).to_be_focused()

    def commit(action, target):
        review(action, target)
        before = rev()
        count = len(writes)
        with page.expect_navigation():
            get("confirm").press("Enter")
        assert len(writes) == count + 1 and writes[-1][1] == att(target) + "?rev=" + before
        assert rev() != before and current()["value"] == 9007199254740993
        assert fixture.get(att(sibling)).body() == binary
        expect(panel.locator("summary")).to_be_visible()
        panel.locator("summary").press("Enter")
        expect(get("revision")).to_contain_text(rev())

    def download():
        get("picker").select_option(name)
        expect(get("meta")).to_contain_text(str(len(binary)) + " bytes")
        expected = att(name) + "?rev=" + rev()
        with page.expect_download() as result:
            with page.expect_response(lambda r: r.url == expected):
                get("download").press("Enter")
        assert result.value.path().read_bytes() == binary and "/" not in result.value.suggested_filename
        expect(status).to_contain_text("Download started")

    login(member)
    snapshot = current()
    native_stub = snapshot["_attachments"][sibling]
    assert native_stub["stub"] is True and native_stub["length"] == len(binary)
    for overrides in [{"_attachments": v} for v in [False, None, [], {sibling: None},
                      *[{sibling: {**native_stub, key: value}} for key, value in
                        [("stub", False), ("length", "1"), ("revpos", None), ("content_type", 1), ("digest", 7)]]]] + [{"_deleted": True}]:
        page.goto(entry)
        page.route(docurl, lambda r: r.fulfill(json={**snapshot, **overrides}), times=1)
        panel.locator("summary").click()
        expect(get("reload")).to_be_visible()
        for action in ["add", "replace", "remove", "confirm"]:
            expect(get(action)).to_be_hidden()
    assert not writes and rev() == snapshot["_rev"] and fixture.get(att(sibling)).body() == binary

    # Even a well-formed inventory can omit a name. The revision-specific HEAD
    # must block Upload when that attachment actually exists.
    page.goto(entry)
    page.route(docurl, lambda r: r.fulfill(json={**snapshot, "_attachments": {}}), times=2)
    panel.locator("summary").click()
    expect(get("revision")).to_contain_text(rev())
    choose(sibling, b"must stay unsent")
    review("add", sibling)
    with page.expect_response(lambda r: r.request.method == "HEAD" and r.url == att(sibling) + "?rev=" + snapshot["_rev"]) as exists:
        get("confirm").click()
    assert exists.value.status == 200
    expect(status).to_contain_text("Nothing sent")
    assert not writes and rev() == snapshot["_rev"] and fixture.get(att(sibling)).body() == binary

    page.goto(entry)
    legacy = {**snapshot, "_attachments": {sibling: {k: v for k, v in native_stub.items() if k != "digest"}}}
    page.route(docurl, lambda r: r.fulfill(json=legacy), times=1)
    panel.locator("summary").click()
    expect(get("revision")).to_contain_text(rev())
    expect(get("meta")).to_contain_text(str(len(binary)) + " bytes")
    expect(get("picker")).to_have_value(sibling)
    assert not writes

    empty = fixture.put(dburl + "/empty", data={}).json()
    page.goto(base + "/_utils/v2/?" + urlencode({"db": db, "doc": "empty"}))
    panel.locator("summary").click()
    expect(get("revision")).to_contain_text(empty["rev"])
    expect(get("meta")).to_contain_text("No attachments")
    open_panel()
    download()
    choose("oversize.bin", b"x" * (8 * 1024 * 1024 + 1))
    expect(get("add")).to_be_disabled()
    expect(status).to_contain_text("8 MiB")
    choose("new.bin", b"upload")
    review("add", "new.bin")
    get("cancel").click()
    assert not writes
    commit("add", "new.bin")
    assert fixture.get(att("new.bin")).body() == b"upload"
    get("picker").select_option(name)
    choose("replacement.bin", b"replacement\x00")
    commit("replace", name)
    assert fixture.get(att(name)).body() == b"replacement\x00"
    get("picker").select_option("new.bin")
    commit("remove", "new.bin")
    assert fixture.get(att("new.bin")).status == 404
    panel.screenshot(path=evidence / "attachments-desktop.png")

    # Another writer advances the doc after preflight; receive an actual native 409.
    get("picker").select_option(name)
    review("remove", name)
    def conflict(route):
        assert fixture.put(att("concurrent.bin") + "?rev=" + rev(), data=b"another writer").ok
        response = route.fetch(max_redirects=0)
        assert response.status == 409
        route.fulfill(response=response)
    page.route(att(name) + "?*", conflict, times=1)
    get("confirm").click()
    expect(status).to_contain_text("HTTP 409")
    assert fixture.get(att(name)).body() == b"replacement\x00"
    open_panel()
    expect(get("remove")).to_be_disabled()
    get("ack").click()

    # Deliver a gateway error after a genuine commit; reload never retries it.
    get("picker").select_option(name)
    choose("lost.bin", binary)
    review("replace", name)
    count = len(writes)
    def lost(route):
        assert route.fetch(max_redirects=0).status == 201
        route.fulfill(status=502, body="gateway")
    page.route(att(name) + "?*", lost, times=1)
    get("confirm").click()
    expect(status).to_contain_text("Outcome unconfirmed")
    open_panel()
    expect(get("ack")).to_be_visible()
    expect(status).to_contain_text("Replace “" + name + "”")
    expect(get("remove")).to_be_disabled()
    get("ack").press("Enter")
    expect(get("ack")).to_be_hidden()
    assert len(writes) == count + 1 and fixture.get(att(name)).body() == binary

    # Two normal live branches replicated into the same target. Changing the
    # winning leaf must leave the sibling leaf and its bytes addressable.
    source_db = db + "-branches"
    source = base + "/" + source_db
    assert fixture.put(source + "?q=1&n=1").ok
    try:
        assert fixture.put(source + "/_security", data={"members": {"names": [member]}}).ok
        origin = os.getenv("DOE_REPLICATION_URL", base).rstrip("/")
        auth = {"basic": {"username": member, "password": os.environ["DOE_TEST_PASSWORD"]}}
        replication = {"source": {"url": origin + "/" + source_db, "auth": auth},
                       "target": {"url": origin + "/" + db, "auth": auth}, "doc_ids": ["branches"]}
        assert fixture.put(source + "/branches", data={"label": "root"}).ok
        assert fixture.post(base + "/_replicate", data=replication).json()["ok"]
        root = fixture.get(dburl + "/branches").json()["_rev"]
        for target, label in [(source, "source"), (dburl, "target")]:
            data = base64.b64encode(label.encode()).decode()
            assert fixture.put(target + "/branches", data={"_rev": root, "label": label, "_attachments": {
                "leaf.bin": {"data": data, "content_type": "application/octet-stream"}}}).ok
        assert fixture.post(base + "/_replicate", data=replication).json()["ok"]
        branches = dburl + "/branches"
        winner = fixture.get(branches + "?conflicts=true").json()
        other, = winner["_conflicts"]
        old_bytes = fixture.get(branches + "/leaf.bin?rev=" + other).body()
        page.goto(base + "/_utils/v2/?" + urlencode({"db": db, "doc": "branches"}))
        expect(panel.locator("summary")).to_be_visible()
        panel.locator("summary").press("Enter")
        get("remove").click()
        expect(get("question")).to_contain_text(winner["_rev"])
        with page.expect_navigation():
            get("confirm").press("Enter")
        after = fixture.get(branches + "?conflicts=true").json()
        assert after["_conflicts"] == [other] and after["label"] == winner["label"]
        assert "leaf.bin" not in after.get("_attachments", {})
        assert fixture.get(branches + "/leaf.bin?rev=" + other).body() == old_bytes
    finally:
        assert fixture.delete(source).ok
    open_panel()

    # A different authorized cookie cannot confirm the original review.
    get("picker").select_option(name)
    review("remove", name)
    count, before = len(writes), rev()
    login(admin)
    get("confirm").click()
    expect(page.locator("#account-status")).to_contain_text("account changed")
    assert len(writes) == count and rev() == before
    login(member)
    open_panel()
    choose("discard.bin", b"unsent")
    review("add", "discard.bin")
    panel.locator("summary").press("Enter")
    expect(get("question")).to_be_empty()
    assert not get("file").input_value()
    assert len(writes) == count

    # Convert this disposable member into an additional reader only.
    grant = grant_document_reader(fixture, base, db, member)
    try:
        assert fixture.put(dburl + "/_security", data={"members": {"names": ["unrelated"]}}).ok
        open_panel()
        download()
        page.set_viewport_size({"width": 360, "height": 740})
        page.emulate_media(color_scheme="dark")
        get("download").focus()
        expect(get("download")).to_be_focused()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        panel.screenshot(path=evidence / "attachments-mobile.png")
        before = rev()
        choose("reader.bin", b"denied")
        review("add", "reader.bin")
        get("confirm").click()
        expect(status).to_contain_text("HTTP 403")
        assert page.request.delete(att(name) + "?rev=" + before).status == 403
        assert rev() == before and fixture.get(att("reader.bin")).status == 404
        assert fixture.get(att(name)).body() == fixture.get(att(sibling)).body() == binary
    finally:
        assert fixture.delete(grant, headers={"X-Couch-Persist": "false"}).ok
        page.close()


with sync_playwright() as pw:
    fixture = pw.request.new_context(http_credentials={"username": admin, "password": os.environ["DOE_ADMIN_PASSWORD"],
                                                      "origin": base, "send": "always"})
    assert fixture.put(dburl + "?q=1&n=1").ok
    try:
        assert fixture.put(dburl + "/_security", data={"members": {"names": [member]}}).ok
        r = fixture.put(docurl, data={"value": 9007199254740993})
        for filename in (name, sibling):
            assert r.ok
            r = fixture.put(att(filename) + "?rev=" + r.json()["rev"], data=binary,
                            headers={"Content-Type": "text/html"})
        assert r.ok
        with pw.chromium.launch(executable_path=os.getenv("CHROMIUM")) as browser:
            exercise(browser, fixture)
    finally:
        assert fixture.delete(dburl).ok
        fixture.dispose()
print("PASS native attachment inspection, binary transfers, stale/lost acknowledgement, account changes, reader denial")
