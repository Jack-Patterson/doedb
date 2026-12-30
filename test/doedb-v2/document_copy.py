"""Run with disposable native fixture credentials, like attachments.py."""
import os
from pathlib import Path
from urllib.parse import quote, urlencode
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from fixtures import grant_document_reader

base = os.environ["DOE_TEST_URL"].rstrip("/")
member = os.environ["DOE_TEST_USER"]
db = "copy-" + uuid4().hex
api = base + "/" + db
source = "north:source/雪?+ %"
target = "north:target/%2F?rev=old+# 雪"
enc = lambda value: quote(value, safe="")
url = lambda name: api + "/" + enc(name)
blob = b"\x00\xff\x00"
evidence = Path(os.environ["DOE_SCREENSHOTS"])


def exercise(page, f):
    get = lambda id: page.locator("#copy-" + id)
    panel, status = get("doc"), get("status")
    entry = base + "/_utils/v2/?" + urlencode({"db": db, "doc": source})
    current = lambda: f.get(url(source)).json()["_rev"]
    writes = []
    page.on("request", lambda r: writes.append(r) if r.method == "COPY" else None)

    def login(which):
        u = "DOE_" + which
        assert page.request.post(base + "/_session", data={
            "name": os.environ[u + "_USER"], "password": os.environ[u + "_PASSWORD"]}).ok

    def open_panel():
        page.goto(entry)
        expect(panel.locator("summary")).to_be_visible()
        panel.locator("summary").press("Enter")
        expect(get("id")).to_be_visible()

    def review(id):
        get("id").fill(id)
        get("review").press("Enter")
        expect(get("question")).to_contain_text(id)
        expect(get("cancel")).to_be_focused()
        expect(get("source")).to_contain_text(current())

    def confirm():
        get("confirm").press("Enter")

    login("TEST")
    page.goto(entry + "&partition=north")
    expect(panel).to_be_hidden()
    global_link = page.get_by_role("link", name="Open this document in the database workspace for copy options")
    global_link.click()
    expect(page).to_have_url(entry)
    open_panel()
    for bad in ["south:other", "_design/foo", source]:
        get("id").fill(bad)
        get("review").press("Enter")
        expect(status).to_contain_text("Choose a different")
    assert not writes
    revision = current()
    review(target)
    get("cancel").press("Enter")
    expect(get("id")).to_be_visible()
    assert not writes
    review(target)
    panel.screenshot(path=evidence / "copy-desktop.png")
    confirm()
    expect(status).to_contain_text("Copied to")
    assert len(writes) == 1 and writes[0].headers["destination"] == enc(target)
    assert writes[0].url == url(source) + "?rev=" + revision
    assert f.get(url(target)).json()["big"] == 9007199254740993
    assert f.get(url(target) + "/binary").body() == blob and current() == revision
    get("result").click()
    expect(page.locator("#detail-title")).to_have_text(target)
    expect(page.locator("#document-json")).to_contain_text("9007199254740993")

    # Live destination introduced between review and the native create-only COPY.
    race = "north:race"
    open_panel()
    review(race)
    prior = f.put(url(race), data={"keep": True}).json()["rev"]
    confirm()
    expect(status).to_contain_text("HTTP 409")
    assert f.get(url(race)).json() == {"_id": race, "_rev": prior, "keep": True}
    assert len(writes) == 2

    # Reuse a deleted ID. A new history entry need not have generation one.
    assert f.delete(url(race) + "?rev=" + prior).ok
    open_panel()
    review(race)
    confirm()
    expect(status).to_contain_text("Copied to")
    assert f.get(url(race)).json()["_rev"].startswith("3-")
    assert f.get(url(race) + "/binary").body() == blob

    lost = "north:uncertain"
    open_panel()
    review(lost)
    count = len(writes)
    def substitute(route):
        if route.request.method != "COPY":
            route.continue_()
            return
        assert route.fetch(max_redirects=0).status == 201
        route.fulfill(status=502, body="unconfirmed")
    page.route(url(source) + "?rev=*", substitute)
    confirm()
    expect(status).to_contain_text("unconfirmed")
    page.unroute(url(source) + "?rev=*", substitute)
    page.reload()
    panel.locator("summary").click()
    expect(get("review")).to_be_hidden()
    expect(get("check")).to_be_visible()
    get("check").focus()
    expect(get("check")).to_be_focused()
    get("check").press("Enter")
    expect(status).to_contain_text("does not establish who created it")
    expect(get("ack")).to_be_visible()
    get("ack").press("Enter")
    expect(get("ack")).to_be_hidden()
    assert len(writes) == count + 1 and f.get(url(lost) + "/binary").body() == blob

    # A committed COPY whose acknowledgement belongs to a retired workspace.
    held = "north:held"
    open_panel()
    review(held)
    def change_after_commit(route):
        assert route.fetch(max_redirects=0).status == 201
        login("ADMIN")
        route.fulfill(status=201, json={"ok": True})
    page.route(url(source) + "?rev=*", change_after_commit, times=1)
    confirm()
    expect(page.locator("#account-status")).to_contain_text("workspace is closed")
    assert f.get(url(held) + "/binary").body() == blob
    open_panel()  # Another account cannot see the original caller's receipt.
    expect(get("check")).to_be_hidden()
    login("TEST")
    page.goto(entry)
    panel.locator("summary").click()
    expect(status).to_contain_text(held)
    get("check").click()
    expect(get("ack")).to_be_visible()
    get("ack").click()
    expected_writes = len(writes)

    # Same page, silently sign in another authorized account before confirmation.
    refused = "north:not-sent"
    open_panel()
    review(refused)
    login("ADMIN")
    confirm()
    expect(page.locator("#account-status")).to_contain_text("workspace is closed")
    assert len(writes) == expected_writes and f.get(url(refused)).status == 404

    open_panel()
    review(refused)
    assert f.put(url(source) + "/second?rev=" + current(), data=blob).ok
    confirm()
    expect(status).to_contain_text("source revision or access changed")
    assert len(writes) == expected_writes
    open_panel()
    review(refused)
    page.emulate_media(color_scheme="dark")
    page.set_viewport_size({"width": 360, "height": 800})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    panel.screenshot(path=evidence / "copy-360-dark.png")
    confirm()
    expect(status).to_contain_text("Copied to")
    assert f.get(url(refused) + "/second").body() == blob

    login("TEST")
    open_panel()
    denied = "north:denied"
    review(denied)
    def revoke_at_write(route):
        assert f.put(api + "/_security", data={"members":{"names":["someone-else"]}}).ok
        response = route.fetch(max_redirects=0)
        assert response.status == 403
        route.fulfill(response=response)
    page.route(url(source) + "?rev=*", revoke_at_write, times=1)
    confirm()
    expect(status).to_contain_text("HTTP 403")
    assert f.get(url(denied)).status == 404
    assert f.put(api + "/_security", data={"members":{"names":[member]}}).ok
    open_panel()
    review(denied)
    grant = grant_document_reader(f, base, db, member)
    try:
        assert f.put(api + "/_security", data={"members":{"names":["someone-else"]}}).ok
        count = len(writes)
        confirm()
        expect(status).to_contain_text("unavailable")
        assert len(writes) == count
        assert page.request.get(url(source)).ok
        assert page.request.fetch(url(source) + "?rev=" + current(), method="COPY",
            headers={"Destination": enc(denied)}).status == 403
        assert f.get(url(denied)).status == 404
        page.goto(entry)
        panel.locator("summary").click()
        expect(status).to_contain_text("unavailable")
        expect(get("id")).to_be_hidden()
    finally:
        assert f.delete(grant, headers={"X-Couch-Persist":"false"}).ok
    assert page.request.get(url(source)).status == 403
    assert page.request.fetch(url(source) + "?rev=" + current(), method="COPY",
        headers={"Destination": enc(denied)}).status == 403
    assert f.get(url(denied)).status == 404


with sync_playwright() as pw:
    admin = pw.request.new_context(http_credentials={"username": os.environ["DOE_ADMIN_USER"],
        "password": os.environ["DOE_ADMIN_PASSWORD"], "origin": base, "send": "always"})
    assert admin.put(api + "?q=1&n=1&partitioned=true").status == 201
    try:
        assert admin.put(api + "/_security", data={"members":{"names":[member]}}).ok
        assert admin.put(url(source), data={"big": 9007199254740993,
            "_attachments": {"binary": {"content_type":"application/octet-stream", "data":"AP8A"}}}).ok
        missing = admin.fetch(url(source) + "?rev=9-no-body", method="COPY", headers={"Destination":"north%3Amissing"})
        assert missing.status == 404 and admin.get(url("north:missing")).status == 404
        with pw.chromium.launch(executable_path=os.getenv("CHROMIUM")) as browser:
            exercise(browser.new_page(viewport={"width": 1180, "height": 820}), admin)
    finally:
        assert admin.delete(api).ok
print("PASS native document COPY, attachment bytes, ordinary/admin/reader, conflict, tombstone, receipts and changed caller")
