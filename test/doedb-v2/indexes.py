"""Exercise Mango index inventory and explicit creation on a disposable fork."""
import os
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from fixtures import grant_document_reader

base = os.environ["DOE_TEST_URL"].rstrip("/")
db = "indexes-" + uuid4().hex
database = base + "/" + db
endpoint = database + "/_index"
member = os.environ["DOE_TEST_USER"]
evidence = Path(os.environ["DOE_SCREENSHOTS"])
evidence.mkdir(parents=True, exist_ok=True)
body = '''{
  "index": {"fields":["reading"], "partial_filter_selector":{"reading":{"$gte":9007199254740993}}},
  "type":"json", "name":"by-reading"
}'''


def inventory(response):
    return response.request.method == "GET" and response.url == endpoint


def enter(browser, user, password):
    page = browser.new_page(viewport={"width": 1160, "height": 780})
    page.goto(base + "/_utils/v2/?db=" + db)
    form = page.locator("#signin")
    form.get_by_label("Username").fill(user)
    form.get_by_label("Password").fill(password)
    form.get_by_role("button", name="Sign in", exact=True).press("Enter")
    expect(page.locator("#indexes > summary")).to_be_visible()
    with page.expect_response(inventory) as read:
        page.locator("#indexes > summary").press("Enter")
    assert read.value.ok
    expect(page.locator("#index-list")).to_contain_text("_all_docs (special)")
    return page


def submit(page, wire, capture=False):
    page.locator("#index-body").fill(wire)
    page.locator("#review-index").press("Enter")
    expect(page.locator("#cancel-index")).to_be_focused()
    expect(page.locator("#index-question")).to_contain_text(db)
    expect(page.locator("#index-question")).to_contain_text("may create, reuse or update")
    if capture:
        page.locator("#index-confirmation").screenshot(path=evidence / "confirm-desktop.png")
        page.set_viewport_size({"width": 360, "height": 740})
        page.emulate_media(color_scheme="dark")
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        page.locator("#indexes").screenshot(path=evidence / "confirm-mobile.png")
        page.set_viewport_size({"width": 1160, "height": 780})
        page.emulate_media(color_scheme="light")
    with page.expect_response(inventory), page.expect_response(
            lambda r: r.url == endpoint and r.request.method == "POST") as write:
        page.locator("#create-index").press("Enter")
    assert write.value.request.post_data == wire
    return write.value


def exercise(fixture, browser):
    assert fixture.put(database + "/_security", data={"members": {"names": [member]}}).ok
    sample = database + "/unchanged"
    revision = fixture.put(sample, data={"reading": 3}).json()["rev"]
    ordinary = enter(browser, member, os.environ["DOE_TEST_PASSWORD"])
    denied = submit(ordinary, body)
    assert denied.status in (401, 403, 500), denied.status
    expect(ordinary.locator("#index-status")).to_contain_text("HTTP " + str(denied.status))
    assert fixture.get(endpoint).json()["total_rows"] == 1
    print("Member creation HTTP", denied.status)
    # DB-local administrators use the same native write endpoint.
    assert fixture.put(database + "/_security", data={"admins": {"names": [member]},
                                                      "members": {"names": [member]}}).ok
    ordinary.reload()
    expect(ordinary.locator("#indexes > summary")).to_be_visible()
    if not ordinary.locator("#indexes").evaluate("el => el.open"):
        ordinary.locator("#indexes > summary").press("Enter")
    if denied.status == 500:
        expect(ordinary.locator("#review-index")).to_be_hidden()
        expect(ordinary.locator("#checked-indexes")).to_be_visible()
        ordinary.locator("#checked-indexes").press("Enter")
    local = submit(ordinary, '{"index":{"fields":["location"]},"name":"by-location"}')
    assert local.ok and local.json()["result"] == "created"
    expect(ordinary.locator("#index-list")).to_contain_text("by-location")
    assert fixture.put(database + "/_security", data={"members": {"names": [member]}}).ok
    ordinary.close()

    page = enter(browser, os.environ["DOE_ADMIN_USER"], os.environ["DOE_ADMIN_PASSWORD"])
    writes = []
    page.on("request", lambda r: writes.append((r.url, r.post_data)) if r.method != "GET" else None)
    editor = page.locator("#index-body")
    status = page.locator("#index-status")
    review = page.locator("#review-index")
    items = page.locator("#index-list")
    for draft in ['{', '{"index":{"fields":["a"]},"ddoc":"custom"}',
                  '{"index":{"fields":["a"]},"type":"text","type":"json"}']:
        editor.fill(draft)
        review.press("Enter")
        expect(editor).to_be_focused()
        expect(status).to_contain_text("valid JSON")
    editor.fill(body)
    review.press("Enter")
    page.locator("#cancel-index").press("Enter")
    expect(editor).to_have_value(body)
    with page.expect_response(inventory):
        page.locator("#refresh-indexes").press("Enter")
    assert writes == []
    invalid = '{"index":{"fields":[{"reading":"sideways"}]}}'
    bad = submit(page, invalid)
    assert bad.status == 400
    expect(status).to_contain_text(bad.json()["reason"])
    ok = submit(page, body)
    assert ok.ok and ok.json()["result"] == "created"
    label = ok.json()["id"] + " · by-reading (json)"
    row = items.get_by_text(label, exact=True)
    row.click()
    expect(row.locator("..").locator("pre")).to_contain_text("9007199254740993")
    with page.expect_response(inventory) as read:
        page.locator("#refresh-indexes").press("Enter")
    listed = next(i for i in read.value.json()["indexes"] if i["name"] == "by-reading")
    assert listed["ddoc"] == ok.json()["id"] and listed["type"] == "json"
    assert listed["def"]["partial_filter_selector"]["reading"]["$gte"] == 9007199254740993
    assert listed["def"]["fields"] == [{"reading": "asc"}]
    raw = items.get_by_text("Raw inventory response", exact=True)
    raw.click()
    assert raw.locator("..").locator("pre").text_content() == read.value.text()
    raw.click()
    again = submit(page, body)
    assert again.json()["result"] == "exists"
    expect(status).to_contain_text("Mango reported “exists”")
    # Simulate normal edits to the auto-derived design document with native Mango.
    design = ok.json()["id"]
    for name in ["by-reading", "sibling"]:
        changed = fixture.post(endpoint, data={"ddoc": design, "name": name, "index": {"fields": [name]}})
        assert changed.ok and changed.json()["id"] == design
    def definitions():
        return {i["name"]: i["def"] for i in fixture.get(endpoint).json()["indexes"] if i["ddoc"] == design}
    before = definitions()
    assert before["by-reading"]["fields"] == [{"by-reading": "asc"}]
    restored = submit(page, body, capture=True)
    assert restored.json() == {"result": "created", "id": design, "name": "by-reading"}
    assert definitions() == {"sibling": before["sibling"], "by-reading": listed["def"]}
    expect(status).to_contain_text("Mango reported “created”")
    page.locator("#indexes").screenshot(path=evidence / "indexes-desktop.png")

    lost_body = '{"name":"second","index":{"fields":["temperature"]}}'

    def lost(route):
        if route.request.method != "POST":
            route.continue_()
            return
        saved = route.fetch(max_retries=0, max_redirects=0)
        assert saved.ok and saved.json()["result"] == "created"
        route.fulfill(status=502, content_type="text/plain", body="Unavailable")

    page.route(endpoint, lost)
    assert submit(page, lost_body).status == 502
    expect(status).to_contain_text("outcome unknown")
    expect(items).to_contain_text("second (json)")
    expect(editor).to_have_value(lost_body)
    expect(review).to_be_hidden()
    page.locator("#indexes > summary").press("Enter")
    page.locator("#indexes > summary").press("Enter")
    expect(review).to_be_hidden()
    page.set_viewport_size({"width": 360, "height": 740})
    page.emulate_media(color_scheme="dark")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    page.locator("#indexes").screenshot(path=evidence / "indexes-mobile.png")
    page.unroute(endpoint, lost)
    # A full reload reads the receipt before allowing another review.
    with page.expect_response(inventory):
        page.reload()
        expect(page.locator("#indexes > summary")).to_be_visible()
        if not page.locator("#indexes").evaluate("el => el.open"):
            page.locator("#indexes > summary").press("Enter")
    expect(status).to_contain_text("Previous index request outcome unconfirmed")
    expect(review).to_be_hidden()
    expect(items).to_contain_text("second (json)")
    # Exercise a real BFCache restoration of the open panel and its fresh GET.
    page.evaluate("addEventListener('pageshow', e => window.wasRestored = e.persisted)")
    url = page.url
    page.goto(base + "/_utils/v2/?db=empty")
    with page.expect_response(inventory):
        page.evaluate("history.back()")
    expect(page).to_have_url(url)
    assert page.evaluate("window.wasRestored === true")
    expect(review).to_be_hidden()
    expect(page.locator("#checked-indexes")).to_be_visible()
    page.locator("#checked-indexes").press("Enter")
    expect(editor).to_be_focused()
    expect(review).to_be_enabled()
    # Leave the page while a real committed POST still awaits its response.
    pending_body = '{"index":{"fields":["pending"]},"name":"interrupted"}'
    held = []

    def hold_ack(route):
        if route.request.method == "POST":
            assert route.fetch(max_retries=0, max_redirects=0).json()["result"] == "created"
            held.append(route)
            page.evaluate("window.upstreamSaved = true")
        else:
            route.continue_()
    page.route(endpoint, hold_ack)
    editor.fill(pending_body)
    review.press("Enter")
    page.locator("#create-index").press("Enter")
    page.wait_for_function("window.upstreamSaved")
    assert page.evaluate("sessionStorage.getItem('doedb.v2.index:' + JSON.stringify([workspaceCaller, db]))") == "1"
    page.reload()
    held.pop().abort()
    page.unroute(endpoint, hold_ack)
    expect(page.locator("#indexes > summary")).to_be_visible()
    if not page.locator("#indexes").evaluate("el => el.open"):
        page.locator("#indexes > summary").press("Enter")
    expect(status).to_contain_text("Previous index request outcome unconfirmed")
    expect(items).to_contain_text("interrupted (json)")
    expect(review).to_be_hidden()
    expect(page.locator("#checked-indexes")).to_be_visible()
    page.locator("#checked-indexes").press("Enter")
    expect(review).to_be_enabled()
    assert writes == [(endpoint, wire) for wire in (invalid, body, body, body, lost_body, pending_body)]
    assert fixture.get(endpoint).json()["total_rows"] == 6
    assert fixture.get(sample).json()["_rev"] == revision
    page.close()

    # Revoke membership after the list has been shown. A standalone document
    # reader can still open this workspace but cannot read the index endpoint.
    page = enter(browser, member, os.environ["DOE_TEST_PASSWORD"])
    expect(page.locator("#index-list")).to_contain_text("by-reading")
    assert fixture.put(database + "/_security", data={"members": {"names": ["other-account"]}}).ok
    response = submit(page, '{"index":{"fields":["attempt"]}}')
    assert response.status == 403
    expect(page.locator("#index-status")).to_contain_text("rejected. HTTP 403")
    expect(page.locator("#inventory-status")).to_contain_text("HTTP 403")
    expect(page.locator("#index-list")).to_be_empty()
    expect(page.locator("#review-index")).to_be_disabled()
    assert fixture.get(endpoint).json()["total_rows"] == 6
    page.close()


with sync_playwright() as runtime:
    fixture = runtime.request.new_context(http_credentials={
        "username": os.environ["DOE_ADMIN_USER"], "password": os.environ["DOE_ADMIN_PASSWORD"],
        "origin": base, "send": "always"})
    assert fixture.put(database + "?q=1&n=1").ok
    grant = None
    try:
        if os.getenv("DOE_TEST_ADDITIONAL_READER") == "1":
            grant = grant_document_reader(fixture, base, db, member)
        browser = runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"),
                                          ignore_default_args=["--disable-back-forward-cache"])
        exercise(fixture, browser)
        browser.close()
    finally:
        if grant:
            assert fixture.delete(grant, headers={"X-Couch-Persist": "false"}).ok
        assert fixture.delete(database).ok
        fixture.dispose()
print("PASS — native index metadata, exact creation, denied and uncertain writes, desktop and mobile")
