"""Section navigation on the disposable native V2 release."""
import os
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from fixtures import grant_document_reader


def check(p, stack):
    base = os.environ["DOE_TEST_URL"]
    home = base + "/_utils/v2/"
    member = os.environ["DOE_TEST_USER"]
    fixture = p.request.new_context()
    stack.callback(fixture.dispose)

    def login(api, role):
        assert api.post(base + "/_session", data={"name": os.environ[role + "_USER"],
                                                  "password": os.environ[role + "_PASSWORD"]}).ok

    login(fixture, "DOE_ADMIN")
    # Refuse to reuse any existing database, including a previous failed run.
    db = "orchard-notes"
    reader_db = "orchard-notes-reading"
    for name in (db, reader_db):
        url = base + "/" + name
        assert fixture.get(url).status == 404
        assert fixture.put(url, params={"q": "1", "n": "1", "partitioned": str(name == db).lower()}).status == 201
        stack.callback(fixture.delete, url)
        assert fixture.put(url + "/_security", data={"members": {"names": [member if name == db else "other-fixture-user"]}}).ok
        assert fixture.post(url + "/_bulk_docs", data={"docs": [{"_id": doc} for doc in
                            ["east:apple", "east:pear", "west:plum"]]}).ok
    grant = grant_document_reader(fixture, base, reader_db, member)
    stack.callback(fixture.delete, grant, headers={"X-Couch-Persist": "false"})

    browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"), ignore_default_args=["--disable-back-forward-cache"])
    stack.callback(browser.close)
    page = browser.new_page(viewport={"width": 1200, "height": 840})
    page.add_init_script("addEventListener('pageshow',e=>{if(e.persisted)sessionStorage.setItem('fixture.nav.bfcache','yes')})")
    nav = page.get_by_role("navigation", name="Workspace sections", include_hidden=True)
    requests = []
    page.on("request", lambda r: requests.append((r.method, urlsplit(r.url).path)))
    entry = home + "?db=" + db

    def sections(*labels):
        expect(nav.get_by_role("button")).to_have_text(list(labels))

    def jump(name, heading):
        button = nav.get_by_role("button", name=name, exact=True)
        button.press("Enter")
        expect(heading).to_be_focused()
        expect(button).to_have_attribute("aria-current", "location")

    # Anonymous landing and never-authorized access.
    page.goto(home)
    expect(page.locator("#status")).to_contain_text("restricted")
    expect(page.locator("#database")).to_be_visible()
    expect(nav).to_be_hidden()
    page.goto(entry)
    expect(page.locator("#signin")).to_be_visible()
    expect(nav).to_be_hidden()
    expect(page.locator("#query-group")).to_be_hidden()

    login(page.request, "DOE_TEST")
    page.goto(home)
    sections("Databases", "Management")
    expect(page.locator("#status")).to_contain_text("restricted")
    jump("Databases", page.locator("#database"))
    jump("Management", page.locator("#manage-group > h2"))
    expect(page.locator("#start-db")).to_be_visible()
    expect(page.locator("#user-directory")).to_have_count(0)

    requests.clear()
    page.goto(entry)
    sections("Documents", "Queries", "Activity", "Management")
    expect(page.locator("#results li")).to_have_count(3)
    # Only the existing session and all-documents route may read native data.
    assert {path for _, path in requests if not path.startswith("/_utils/")} == {"/_session", "/" + db + "/_all_docs"}
    before = len(requests)
    length = page.evaluate("history.length")
    for name, selector in [("Management", "#manage-group > h2"), ("Activity", "#activity-group > h2"),
                           ("Queries", "#query-group > h2"), ("Documents", "#section")]:
        jump(name, page.locator(selector))
    assert len(requests) == before and page.url == entry and page.evaluate("history.length") == length
    expect(page.locator("main details[open]")).to_have_count(0)
    page.evaluate("document.activeElement.blur(); scrollTo(0,document.documentElement.scrollHeight)")
    expect(nav.get_by_role("button", name="Management")).to_have_attribute("aria-current", "location")
    page.evaluate("scrollTo(0,0)")
    expect(nav.get_by_role("button", name="Documents")).to_have_attribute("aria-current", "location")
    shots = Path(os.environ["DOE_SCREENSHOTS"])
    shots.mkdir(exist_ok=True, parents=True)
    for name, w, h, mode in [("desktop",1200,840,"light"), ("phone",360,800,"dark"), ("phone-light",360,800,"light")]:
        page.set_viewport_size({"width": w, "height": h})
        page.emulate_media(color_scheme=mode)
        page.evaluate("scrollTo(0,0)")
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        assert nav.bounding_box()["width"] <= w
        page.screenshot(path=shots / ("after-" + name + ".png"))

    # Same caller and no draft: a restored global page reuses the retained
    # sections after the normal session check, without a second database read.
    native = "/" + db + "/_all_docs"
    reads = requests.count(("GET", native))
    page.goto(base + "/_up")
    page.go_back(wait_until="commit")
    sections("Documents", "Queries", "Activity", "Management")
    assert page.evaluate("sessionStorage.getItem('fixture.nav.bfcache')") == "yes"
    assert requests.count(("GET", native)) == reads
    before = len(requests)
    # Navigation preserves an open panel, its local draft, and receipt state.
    jump("Queries", page.locator("#query-group > h2"))
    page.keyboard.press("Tab")
    expect(page.locator("#explain > summary")).to_be_focused()
    page.keyboard.press("Enter")
    draft = '{"selector":{"_id":"east:pear"}}'
    page.locator("#query").fill(draft)
    receipt = 'doedb.v2.index:' + page.evaluate("JSON.stringify([workspaceCaller, db])")
    page.evaluate("k=>sessionStorage.setItem(k,'1')", receipt)
    jump("Activity", page.locator("#activity-group > h2"))
    jump("Queries", page.locator("#query-group > h2"))
    expect(page.locator("#query")).to_have_value(draft)
    assert page.evaluate("k=>sessionStorage.getItem(k)", receipt) == "1"
    assert page.url == entry and len(requests) == before
    with page.expect_response(lambda r: urlsplit(r.url).path == "/" + db + "/_find") as found:
        page.locator("#run-query").click()
    assert [d["_id"] for d in found.value.json()["docs"]] == ["east:pear"]
    page.goto(base + "/_up")
    page.go_back(wait_until="commit")
    expect(page.locator("#account-status")).to_contain_text("previous workspace is closed")
    assert page.evaluate("sessionStorage.getItem('fixture.nav.bfcache')") == "yes"
    expect(nav).to_be_hidden()
    page.locator("#account-check").click()
    expect(page.locator("#account-recovery textarea")).to_have_value(draft)
    assert page.evaluate("k=>sessionStorage.getItem(k)", receipt) == "1"

    for part, count in [("east",2), ("empty",0)]:
        page.goto(entry + "&partition=" + part)
        sections("Documents", "Queries")
        expect(page.locator("#results li")).to_have_count(count)
        jump("Queries", page.locator("#query-group > h2"))
        expect(page.locator("#indexes > summary")).to_be_visible()
        expect(page.locator("#index-management")).to_be_hidden()
        expect(page.locator("#manage-group")).to_be_hidden()
    page.goto(home + "?db=" + reader_db + "&doc=east%3Aapple")
    expect(page.locator("#edit-hint")).to_contain_text("cannot submit edits")
    sections("Documents", "Queries")
    jump("Documents", page.locator("#section"))
    expect(page.locator("#document-json")).to_contain_text("east:apple")
    jump("Queries", page.locator("#query-group > h2"))
    page.locator("#explain > summary").click()
    page.locator("#query").fill('{"selector":{}}')
    with page.expect_response(lambda r: urlsplit(r.url).path == "/" + reader_db + "/_find") as denied:
        page.locator("#run-query").click()
    assert denied.value.status == 403
    expect(page.locator("#find-status")).to_contain_text("HTTP 403")
    expect(page.locator("#find-results")).to_be_empty()
    page.goto(home + "?db=" + reader_db + "&partition=east")
    expect(page.locator("#status")).to_contain_text("403")
    expect(nav).to_be_hidden()

    login(page.request, "DOE_ADMIN")
    page.goto(home)
    sections("Databases", "Activity", "Management")
    expect(page.locator("#user-directory > summary")).to_be_visible()
    jump("Activity", page.locator("#activity-group > h2"))
    page.keyboard.press("Tab")
    expect(page.locator("#active-tasks > summary")).to_be_focused()
    expect(page.locator("#active-tasks")).not_to_have_attribute("open", "")
    print("PASS native admin, member, reader, guest, populated/empty partition, no requests on section jumps, keyboard, draft/receipt, actual BFCache and responsive layouts.")


if __name__ == "__main__":
    with sync_playwright() as runtime, ExitStack() as cleanup:
        check(runtime, cleanup)
