"""Run named view discovery and execution through V2 on a disposable database."""
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from fixtures import grant_document_reader

base = os.environ["DOE_TEST_URL"].rstrip("/")
db = "views-" + uuid4().hex
db_url = base + "/" + db
workspace = base + "/_utils/v2/?db=" + db
admin, member = os.environ["DOE_ADMIN_USER"], os.environ["DOE_TEST_USER"]
design, name = "z field/+?#%", "sum/+?#% α"
label = "_design/" + design + " · " + name
design_url = db_url + "/_design/" + quote(design, safe="")
view_url = design_url + "/_view/" + quote(name, safe="")
evidence = Path(os.environ["DOE_SCREENSHOTS"])
evidence.mkdir(parents=True, exist_ok=True)


def discover(page, button="discover-views", status=200):
    control = page.locator("#" + button)
    expect(control).to_be_visible()
    expect(control).to_be_enabled()
    control.focus()
    expect(control).to_be_focused()
    with page.expect_response(lambda r: r.url.startswith(db_url + "/_design_docs?")) as answer:
        page.keyboard.press("Enter")
    assert answer.value.status == status
    assert ("startkey" in parse_qs(urlsplit(answer.value.url).query)) == (button == "next-designs")


def enter(page, user, password):
    page.goto(workspace)
    form = page.locator("#signin")
    form.get_by_label("Username").fill(user)
    form.get_by_label("Password").fill(password)
    form.get_by_role("button", name="Sign in", exact=True).click()
    summary = page.locator("#views > summary")
    expect(summary).to_be_visible()
    summary.press("Enter")
    discover(page)
    expect(page.locator("#view-controls")).to_be_hidden()
    expect(page.locator("#view-status")).to_contain_text("More design documents")
    discover(page, "next-designs")
    page.locator("#named-view").select_option(label=label)


def run(page, code=200):
    with page.expect_response(lambda r: r.url.startswith(view_url + "?")) as answer:
        page.locator("#run-view").press("Enter")
    assert answer.value.request.method == "GET"
    assert answer.value.status == code
    return answer.value


def check_partition_scope(page, fixture):
    database = db + "-parts"
    url = base + "/" + database
    assert fixture.put(url + "?partitioned=true&q=1&n=1").ok
    try:
        assert fixture.put(url + "/_security", data={"members": {"names": [member]}}).ok
        view = {"values": {"map": "function(d){emit(d._id, 1);}"}}
        for name, options in [("local", {"partitioned": True}), ("inherited", {}), ("global", {"partitioned": False})]:
            assert fixture.put(url + "/_design/" + name, data={"views": view, "options": options}).ok
        assert fixture.put(url + "/north:sample", data={"value": 1}).ok
        page.goto(base + "/_utils/v2/?db=" + database)
        page.locator("#views > summary").click()
        scope = page.locator("#view-scope")
        expect(scope).to_be_visible()
        expect(scope).to_contain_text("Discovery also lists views that require a partition.")
        expect(scope.get_by_role("link")).to_have_attribute("href", "../")
        page.locator("#discover-views").click()
        picker = page.locator("#named-view")
        expect(picker).to_have_accessible_description(scope.inner_text())
        expect(picker.locator("option")).to_have_text([
            "_design/global · values", "_design/inherited · values", "_design/local · values (partition required)"])
        for index, (name, code) in enumerate([("global", 200), ("inherited", 400), ("local", 400)]):
            picker.select_option(index=index)
            with page.expect_response(lambda r: r.url.startswith(url + "/_design/" + name + "/_view/values?")) as answer:
                page.locator("#run-view").press("Enter")
            assert answer.value.status == code
            if code == 200:
                expect(page.locator("#view-results")).to_contain_text("north:sample")
            else:
                reason = answer.value.json()["reason"]
                assert "partition" in reason
                expect(page.locator("#view-status")).to_contain_text(reason)
    finally:
        assert fixture.delete(url).ok


def exercise(browser, fixture):
    page = browser.new_page(viewport={"width": 1160, "height": 780})
    writes = []
    page.on("request", lambda r: writes.append(r.method) if r.method != "GET"
            and r.url.startswith(db_url + "/") and r.url.split("?")[0] != db_url + "/_all_docs" else None)
    enter(page, member, os.environ["DOE_TEST_PASSWORD"])
    result, key, mode = (page.locator(s) for s in ("#view-results", "#view-key", "#view-mode"))
    status = page.locator("#view-status")
    params = {"include_docs": "true", "key": json.dumps("_design/" + design)}
    metadata = fixture.get(db_url + "/_design_docs", params=params).json()["rows"][0]
    assert metadata["key"] == metadata["id"] == metadata["doc"]["_id"]
    assert metadata["value"]["rev"] == metadata["doc"]["_rev"]
    for changed in [{"key": "wrong"}, {"doc": None}, {"value": {}}, {"value": {"rev": "1-other"}}]:
        page.route(db_url + "/_design_docs?*", lambda r: r.fulfill(json={"rows": [{**metadata, **changed}]}), times=1)
        discover(page)
        expect(status).to_contain_text("Could not read the view response.")
        expect(page.locator("#named-view option")).to_have_count(0)
    discover(page)
    discover(page, "next-designs")
    page.locator("#named-view").select_option(label=label)
    key.fill("{")
    page.locator("#run-view").press("Enter")
    expect(status).to_contain_text("valid JSON key")
    expect(key).to_be_focused()
    key.fill("")
    for wire in [r'{"rows":[],"r\u006fws":[]}', r'{"rows":[{"id":"a","\u0069d":"b","key":1,"value":2}]}']:
        page.route(view_url + "?*", lambda r: r.fulfill(content_type="application/json", body=wire), times=1)
        run(page)
        expect(status).to_contain_text("Could not read the view response.")
        expect(result).to_be_empty()
    for rows in [[{"key": 1, "value": 2}], [{"id": "", "key": 1, "value": 2}],
                 [{"id": "a", "key": 1}], [{"id": "a", "key": 1, "value": 2}] * 52]:
        page.route(view_url + "?*", lambda r: r.fulfill(json={"rows": rows}), times=1)
        run(page)
        expect(status).to_contain_text("Could not read the view response.")
        expect(result).to_be_empty()
    wire = '{"rows":[{"id":"mapped","key":{"x":1,"x":2},"value":{"v":-0,"v":9007199254740993}}]}'
    page.route(view_url + "?*", lambda r: r.fulfill(content_type="application/json", body=wire), times=1)
    run(page)
    expect(result.locator("li")).to_have_count(1)
    assert "".join(result.locator("li pre").inner_text().split()) == (
        '{"id":"mapped","key":{"x":1,"x":2},"value":{"v":-0,"v":9007199254740993}}'
    )
    capped = run(page)
    expect(result.locator("li")).to_have_count(50)
    expect(status).to_have_text("Page 1 · 50 rows shown.")
    expect(page.locator("#next-view-page")).to_be_enabled()
    assert len(capped.json()["rows"]) == 51
    key.fill(' [ "north#&+", 7 ] ')
    match = run(page)
    assert parse_qs(urlsplit(match.url).query)["key"] == [key.input_value()]
    expect(result.locator("li")).to_have_count(2)
    assert result.get_by_role("link").all_text_contents() == ["station/a", "station/a"]
    result.get_by_text("Raw view response").click()
    assert result.locator("details pre").text_content() == match.text()
    page.locator("#views > summary").evaluate("el => el.scrollIntoView({block: 'start'})")
    page.screenshot(path=evidence / "views-desktop.png")
    mode.select_option("group")
    page.route(view_url + "?*", lambda r: r.fulfill(json={"rows": [
        {"key": None, "error": "reduce_overflow_error", "reason": "Synthetic reduce error"}]}), times=1)
    run(page)
    expect(status).to_contain_text("Server-reported row errors: 1")
    expect(result.locator("li pre")).to_contain_text("reduce_overflow_error")
    expect(result.get_by_role("link")).to_have_count(0)
    grouped = run(page)
    assert grouped.json()["rows"][0]["value"] == 9007199254740993
    expect(result.locator("li pre")).to_contain_text("9007199254740993")
    expect(result.get_by_role("link")).to_have_count(0)
    page.set_viewport_size({"width": 360, "height": 740})
    page.emulate_media(color_scheme="dark")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    page.locator("#views").screenshot(path=evidence / "views-mobile.png")
    key.fill(" 9007199254740993 ")
    precise = run(page)
    assert parse_qs(urlsplit(precise.url).query)["key"] == [" 9007199254740993 "]
    expect(status).to_have_text("0 rows returned.")
    # A discarded response must not render after the reader changes the key.
    held = []
    page.route(view_url + "?*", lambda route: held.append(route))
    with page.expect_request(lambda r: r.url.startswith(view_url + "?")):
        page.locator("#run-view").press("Enter")
    expect(status).to_have_text("Reading view rows…")
    expect(page.locator("#run-view")).to_be_disabled()
    expect(page.locator("#run-view")).to_be_focused()
    key.fill("null")
    expect(page.locator("#run-view")).to_be_enabled()
    held.pop().fulfill(status=200, content_type="application/json", body='{"rows":[{"value":"stale"}]}')
    page.unroute(view_url + "?*")
    expect(result).to_be_empty()
    mode.select_option("map")
    run(page)
    expect(result.locator("li")).to_have_count(1)
    result.get_by_role("link").click()
    expect(page.locator("#document-json")).to_contain_text('"station/a"')

    page.locator("#views > summary").click()
    discover(page)
    discover(page, "next-designs")
    page.locator("#named-view").select_option(label=label)
    run(page)
    expect(result.locator("li")).to_have_count(50)
    page.locator("#view-filter").select_option("range")
    page.locator("#view-start").fill("null")
    assert fixture.put(db_url + "/_security", data={"members": {"names": ["other-fixture-member"]}}).ok
    if os.getenv("DOE_TEST_ADDITIONAL_READER") == "1":
        allowed = page.request.get(db_url + "/_all_docs", params={"key": '"station/a"', "include_docs": "true"})
        assert allowed.ok and allowed.json()["rows"][0]["doc"]["_id"] == "station/a"
    run(page, 403)
    expect(status).to_contain_text("cannot run views here (HTTP 403)")
    expect(result).to_be_empty()
    expect(page.locator("#named-view option")).to_have_count(0)
    expect(page.locator("#discover-views")).to_be_focused()
    expect(page.locator("#view-start")).to_have_value("")
    discover(page, status=403)
    expect(status).to_contain_text("cannot discover views here (HTTP 403)")
    assert not writes, writes
    check_partition_scope(page, fixture)
    page.close()

    page = browser.new_page()
    enter(page, admin, os.environ["DOE_ADMIN_PASSWORD"])
    page.locator("#view-mode").select_option("total")
    run(page)
    expect(page.locator("#view-results li")).to_have_count(1)
    rev = fixture.get(design_url).json()["_rev"]
    assert fixture.delete(design_url + "?rev=" + rev).ok
    failure = run(page, 404)
    expect(page.locator("#view-status")).to_contain_text(failure.json()["reason"])
    expect(page.locator("#view-results li")).to_have_count(0)
    page.close()


with sync_playwright() as runtime:
    fixture = runtime.request.new_context(http_credentials={
        "username": admin, "password": os.environ["DOE_ADMIN_PASSWORD"], "origin": base, "send": "always"})
    assert fixture.put(db_url + "?q=1&n=1").ok
    grant = None
    try:
        assert fixture.put(db_url + "/_security", data={"members": {"names": [member]}}).ok
        docs = [{"_id": "_design/blank%02d" % n} for n in range(30)]
        docs += [{"_id": "station/a", "sample": True}, {"_id": "bulk", "many": True}]
        bulk = fixture.post(db_url + "/_bulk_docs", data={"docs": docs})
        assert bulk.ok and all(row.get("ok") for row in bulk.json())
        mapper = """function(doc) {
          if (doc.sample) {
            emit(["north#&+", 7], 4503599627370496);
            emit(["north#&+", 7], 4503599627370497);
            emit(null, 0);
          }
          if (doc.many) for (var i = 0; i < 55; i++) emit("bulk", 1);
        }"""
        assert fixture.put(design_url, data={"views": {name: {"map": mapper, "reduce": "_sum"}}}).ok
        if os.getenv("DOE_TEST_ADDITIONAL_READER") == "1":
            grant = grant_document_reader(fixture, base, db, member)
        browser = runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        exercise(browser, fixture)
        browser.close()
    finally:
        if grant:
            assert fixture.delete(grant, headers={"X-Couch-Persist": "false"}).ok
        assert fixture.delete(db_url).ok
        fixture.dispose()
print("PASS — native view discovery, execution, bounds, precision, permissions and layout")
