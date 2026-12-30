"""Exercise native, read-only Mango execution on disposable member databases."""
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from fixtures import grant_document_reader

base = os.environ["DOE_TEST_URL"].rstrip("/")
member = os.environ["DOE_TEST_USER"]
admin = os.environ["DOE_ADMIN_USER"]
evidence = Path(os.environ["DOE_SCREENSHOTS"])
evidence.mkdir(parents=True, exist_ok=True)
database = "find-" + uuid4().hex
db_url = base + "/" + database
endpoint = db_url + "/_find"
workspace = base + "/_utils/v2/?db=" + database
large = 9007199254740993
ids = ["station/" + str(n) for n in range(5)]
query = '''{
  "selector": {"reading":{"$gte":9007199254740993},"bookmark": "test }"},
  "use_index": ["sampling", "by-reading"], "sort":["reading"], "limit":2
}'''


def enter(page, username, password):
    page.goto(workspace)
    signin = page.locator("#signin")
    signin.get_by_label("Username").fill(username)
    signin.get_by_label("Password").fill(password)
    signin.get_by_role("button", name="Sign in", exact=True).click()
    summary = page.locator("#explain > summary")
    expect(summary).to_be_visible()
    summary.focus()
    summary.press("Enter")
    expect(page.locator("#query")).to_be_visible()


def submit(page, button="run-query", expected=200):
    with page.expect_response(lambda r: r.url == endpoint and r.request.method == "POST") as observed:
        page.locator("#" + button).press("Enter")
    response = observed.value
    assert response.status == expected, response.status
    return response


def check_reader_edit(page, fixture):
    doc_url = db_url + "/" + quote(ids[0], safe="")
    original = fixture.get(doc_url).json()
    page.goto(workspace)
    with page.expect_response(lambda r: "/_doedb_capabilities/" in r.url) as report:
        page.locator("#results").get_by_role("link", name=ids[0], exact=True).click()
    assert report.value.status == 200 and report.value.json()["document_submission"] == "not_admitted"
    expect(page.locator("#document-json")).to_contain_text(original["_rev"])
    note = page.locator("#edit-hint")
    expect(note).to_contain_text("cannot submit edits to this document")
    review = page.get_by_role("button", name="Review document", exact=True)
    expect(review).to_have_accessible_description(note.inner_text())
    review.press("Enter")
    expect(page.locator("#draft")).to_have_attribute("readonly", "")
    expect(page.locator("#save-document")).to_be_disabled()
    expect(page.locator("#delete-document")).to_be_enabled()
    page.locator("#close-editor").press("Enter")
    page.set_viewport_size({"width": 360, "height": 740})
    page.emulate_media(color_scheme="dark")
    review.scroll_into_view_if_needed()
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    page.screenshot(path=evidence / "document-reader-mobile.png")
    denied = page.request.put(doc_url, params={"rev": original["_rev"]}, data={"note": "fixture"})
    assert denied.status == 403
    assert fixture.get(doc_url).json() == original


def exercise(browser, fixture, reader_granted):
    page = browser.new_page(viewport={"width": 1160, "height": 780})
    requests, unexpected = [], []

    def observe(request):
        if request.method in ("PUT", "PATCH", "DELETE") or (
            request.method == "POST" and request.url not in (base + "/_session", endpoint)
        ):
            unexpected.append((request.method, urlsplit(request.url).path))
        if request.url == endpoint:
            requests.append(request.post_data)

    page.on("request", observe)
    enter(page, member, os.environ["DOE_TEST_PASSWORD"])
    editor, status = page.locator("#query"), page.locator("#find-status")
    output, more = page.locator("#find-results"), page.locator("#more-matches")
    matches = output.get_by_role("link")
    editor.fill("{")
    editor.press("Tab")
    expect(page.locator("#plan")).to_be_focused()
    page.keyboard.press("Tab")
    expect(page.locator("#run-query")).to_be_focused()
    page.keyboard.press("Enter")
    expect(status).to_have_text("Enter a valid Mango JSON object.")
    expect(editor).to_be_focused()
    assert requests == []

    editor.fill(query)
    def result(wire):
        page.route(endpoint, lambda r: r.fulfill(content_type="application/json", body=wire), times=1)
        submit(page)

    result('{"docs":[{0:1,"sample":"fixture-note"}]}')
    expect(status).to_contain_text("Could not read query results.")
    expect(output).to_be_empty()
    assert "fixture-note" not in status.inner_text()
    for wire in ['{"docs":[null]}', '{"docs":[[]]}', '{"docs":[42]}', '{"docs":[],"warning":false}',
                 '{"docs":[],"bookmark":1}', r'{"docs":[{"_id":"ambiguous"}],"d\u006fcs":[]}',
                 r'{"docs":[{"sample":1}],"bookmark":"first","book\u006dark":"last"}']:
        result(wire)
        expect(status).to_contain_text("Could not read query results.")
        expect(output).to_be_empty()
        expect(more).to_be_hidden()
    result('{"docs":[{"_id":"first","_id":"second","x":1,"x":2}]}')
    expect(output.locator("pre")).to_contain_text('"second"')
    expect(matches).to_have_count(0)
    # JSON whitespace and escaped member names are valid. Duplicate members and
    # numeric spellings must survive even though native JSON.parse normalizes them.
    result('{"docs":[{\r\n' + r'"雪\u0031":[-0,1.20E+09,-9007199254740993],"雪1":9007199254740993}]}')
    expect(status).to_have_text("Page 1 · 1 match.")
    assert "".join(output.locator("pre").inner_text().split()) == (
        '{"雪1":[-0,1.20E+09,-9007199254740993],"雪1":9007199254740993}'
    )
    first = submit(page)
    assert first.request.post_data == query
    token = first.json()["bookmark"]
    expect(status).to_have_text("Page 1 · 2 matches.")
    assert matches.all_text_contents() == ids[:2]
    expect(output.locator("pre").first).to_contain_text(str(large))
    expect(output.locator("pre").first).to_contain_text(str(-large))
    page.screenshot(path=evidence / "find-desktop.png")
    second = submit(page, "more-matches")
    assert second.request.post_data == query[:-1] + ',"bookmark":' + json.dumps(token) + "}"
    expect(status).to_have_text("Page 2 · 2 matches.")
    assert matches.all_text_contents() == ids[2:4]
    warning = page.locator("#paging-note")
    expect(warning).to_be_visible()
    expect(warning).to_contain_text("Changes to documents, indexes or the selected plan can repeat or skip matches.")
    expect(more).to_have_accessible_description(warning.inner_text())
    restart = page.get_by_role("button", name="Restart query", exact=True)
    with page.expect_response(lambda r: r.url == endpoint) as restarted:
        restart.press("Enter")
    assert restarted.value.ok and restarted.value.request.post_data == query
    expect(editor).to_have_value(query)
    expect(status).to_have_text("Page 1 · 2 matches.")
    assert matches.all_text_contents() == ids[:2]
    submit(page, "more-matches")
    expect(status).to_have_text("Page 2 · 2 matches.")
    submit(page, "more-matches")
    expect(status).to_have_text("Page 3 · 1 match.")
    assert matches.all_text_contents() == ids[4:]
    expect(more).to_be_hidden()
    matches.first.click()
    expect(page.locator("#document-json")).to_contain_text(ids[4])
    assert parse_qs(urlsplit(page.url).query)["doc"] == [ids[4]]

    page.goto(workspace)
    page.locator("#explain > summary").click()
    # A pasted bookmark can resume a previous query; nested keys are untouched.
    bookmarked = query[:-1] + ',"book\\u006dark" : ' + json.dumps(token) + "}"
    editor.fill(bookmarked)
    resumed = submit(page)
    assert resumed.request.post_data == bookmarked
    expect(status).to_have_text("Page 1 · 2 matches.")
    final = submit(page, "more-matches")
    assert final.request.post_data == bookmarked.replace(json.dumps(token), json.dumps(resumed.json()["bookmark"]))
    expect(status).to_have_text("Page 2 · 1 match.")

    page.set_viewport_size({"width": 360, "height": 740})
    page.emulate_media(color_scheme="dark")
    editor.fill(query)
    submit(page)
    expect(more).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    page.screenshot(path=evidence / "find-mobile.png")
    projected = '{"selector":{"_id":"station/3"},"fields":["reading"],"limit":1}'
    editor.fill(projected)
    expect(more).to_be_hidden()
    expect(output).to_be_empty()
    assert submit(page).request.post_data == projected
    expect(output.locator("pre")).to_have_count(1)
    expect(matches).to_have_count(0)
    expect(output.locator("pre")).to_contain_text(str(large + 1))
    submit(page, "more-matches")
    expect(status).to_have_text("Page 2 · 0 matches.")
    expect(more).to_be_hidden()

    editor.fill(query.replace('"limit":2', '"skip":1,"limit":1'))
    submit(page)
    expect(status).to_contain_text("Remove skip to page with bookmarks.")
    expect(more).to_be_hidden()
    editor.fill(query.replace('"limit":2', '"limit":0'))
    submit(page)
    expect(status).to_have_text("Page 1 · 0 matches.")
    expect(more).to_be_hidden()
    editor.fill('{"selector":{"_id":"absent"}}')
    submit(page)
    expect(status).to_have_text("Page 1 · 0 matches.")
    editor.fill('{"selector":7}')
    failure = submit(page, expected=400)
    expect(status).to_contain_text("HTTP 400")
    expect(status).to_contain_text(failure.json()["error"])
    expect(status).to_contain_text(failure.json()["reason"])
    output.get_by_text("Server error JSON", exact=True).click()
    assert output.locator("pre").text_content() == failure.text()
    # Editing cancels the active read. Its delayed reply cannot repopulate results.
    held = []
    page.route(endpoint, lambda route: held.append(route))
    editor.fill(query)
    with page.expect_request(lambda r: r.url == endpoint):
        page.locator("#run-query").press("Enter")
    expect(status).to_have_text("Reading matches…")
    count = len(requests)
    page.locator("#run-query").press("Enter")
    assert len(requests) == count
    editor.fill(projected)
    expect(status).to_be_empty()
    held.pop().fulfill(status=200, content_type="application/json", body='{"docs":[{"_id":"outdated"}]}')
    page.unroute(endpoint)
    submit(page)
    expect(output.locator("pre")).to_have_count(1)
    expect(output).not_to_contain_text("outdated")
    editor.fill(query)
    submit(page)
    expect(matches).to_have_count(2)
    assert fixture.put(db_url + "/_security", data={"members": {"names": ["other-fixture-member"]}}).ok
    submit(page, "more-matches", 403)
    expect(status).to_have_text("This session cannot query this database (HTTP 403).")
    expect(page.locator("#run-query")).to_be_focused()
    expect(output).to_be_empty()
    expect(more).to_be_hidden()
    assert not unexpected, unexpected
    if reader_granted:
        check_reader_edit(page, fixture)
    page.close()

    page = browser.new_page()
    enter(page, admin, os.environ["DOE_ADMIN_PASSWORD"])
    page.locator("#query").fill(query)
    submit(page)
    expect(page.locator("#find-results a")).to_have_count(2)
    page.close()


with sync_playwright() as runtime:
    fixture = runtime.request.new_context(http_credentials={
        "username": admin, "password": os.environ["DOE_ADMIN_PASSWORD"], "origin": base, "send": "always"})
    reader_grant = None
    assert fixture.put(db_url + "?q=1&n=1").status == 201
    try:
        assert fixture.put(db_url + "/_security", data={"members": {"names": [member]}}).ok
        assert fixture.post(db_url + "/_index", data={
            "ddoc": "sampling", "name": "by-reading", "index": {"fields": ["reading"]}}).ok
        docs = [{"_id": ident, "reading": large + (n // 3), "low": -large, "bookmark": "test }"}
                for n, ident in enumerate(ids)]
        seeded = fixture.post(db_url + "/_bulk_docs", data={"docs": docs})
        assert seeded.ok and all(item.get("ok") for item in seeded.json())
        browser = runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        if os.getenv("DOE_TEST_ADDITIONAL_READER") == "1":
            reader_grant = grant_document_reader(fixture, base, database, member)
        exercise(browser, fixture, bool(reader_grant))
        browser.close()
    finally:
        if reader_grant:
            assert fixture.delete(reader_grant, headers={"X-Couch-Persist": "false"}).ok
        assert fixture.delete(db_url).ok
        fixture.dispose()
print("PASS — member and admin Mango execution, exact query, pagination, denial and mobile layout")
