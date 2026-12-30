"""Exact-ID and bounded prefix navigation on a disposable native release."""
import json
import os
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, urlencode, quote
from uuid import uuid4

from playwright.sync_api import sync_playwright, expect
from fixtures import grant_document_reader

base = os.environ["DOE_TEST_URL"].rstrip("/")
db = "locate-" + uuid4().hex
api = base + "/" + db
member = os.environ["DOE_TEST_USER"]
prefix = "north:A/雪?%+#"
ids = [prefix + str(i).zfill(2) for i in range(32)] + [prefix+"\ue000", prefix+"\U00010000"]
entry = base + "/_utils/v2/?" + urlencode({"db":db})
scope = entry + "&partition=north"
pictures = Path(os.environ["DOE_SCREENSHOTS"])


def no_document_controls(page):
    for control in ["jump", "field", "attachments", "revisions", "edit-document", "new-document",
                    "document-editor", "views", "indexes", "explain"]:
        expect(page.locator("#" + control)).to_be_hidden()
    expect(page.locator("#detail-results")).to_be_empty()
    expect(page.locator("#attachment-picker option, #rev-left option")).to_have_count(0)


def denied_range(page, fixture, success_first):
    # Hold each native read independently; only the fixture transport reorders delivery.
    page.goto(entry)
    field = page.locator("#locate-id")
    field.fill(ids[0])
    endpoint = api + "/_all_docs?"
    held = {}
    def intercept(route):
        held["selection" if "include_docs" in parse_qs(urlsplit(route.request.url).query) else "range"] = route
        if len(held) == 2:
            page.evaluate("window.locatorReadsHeld = true")
    page.route(endpoint + "*", intercept)
    try:
        field.press("Enter")
        page.wait_for_function("window.locatorReadsHeld === true")
        saved = held["selection"].fetch(max_redirects=0)
        try:
            assert saved.status == 200 and saved.json()["rows"][0]["doc"]["_id"] == ids[0]
            assert fixture.put(api+"/_security",data={"members":{"names":["different-member"]}}).ok
            if success_first:
                # Await the independent post-read identity check before releasing the range.
                with page.expect_response(base + "/_session"):
                    held["selection"].fulfill(response=saved)
                no_document_controls(page)
            with page.expect_response(lambda r: r.url == held["range"].request.url) as denial:
                held["range"].continue_()
            assert denial.value.status == 403
            expect(page.locator("#detail-status")).to_contain_text("does not have access")
            if not success_first:
                with page.expect_response(base + "/_session"):
                    held["selection"].fulfill(response=saved)
            page.wait_for_load_state("networkidle")
            no_document_controls(page)
            expect(page.locator("#results")).to_be_empty()
            expect(page.locator("#locate-document")).to_be_hidden()
            expect(page.locator("#locate-id")).to_have_value("")
            assert page.locator("#clear-prefix").get_attribute("href") is None
        finally:
            saved.dispose()
    finally:
        page.unroute(endpoint + "*", intercept)
        assert fixture.put(api+"/_security",data={"members":{"names":[member]}}).ok


def changed_roles(page, fixture):
    name, password = "locator-member-" + uuid4().hex, uuid4().hex
    user_url = base + "/_users/org.couchdb.user:" + name
    roles = ["locator-team", "locator-observer"]
    assert fixture.put(user_url, data={"name":name, "roles":roles, "type":"user", "password":password}).ok
    try:
        assert fixture.put(api+"/_security",data={"members":{"roles":[roles[0]]}}).ok
        assert page.request.post(base+"/_session",data={"name":name,"password":password}).ok
        restored = page.context.new_page()
        restored.goto(entry + "&" + urlencode({"doc": ids[0]}))
        expect(restored.locator("#document-json")).to_contain_text("9007199254740993")
        restored.wait_for_load_state("networkidle")
        restored.evaluate("""Object.defineProperty(document, "hidden", {configurable:true, value:true});
            document.dispatchEvent(new Event("visibilitychange"))""")
        held = []
        exact = api + "/_all_docs?*include_docs=true*"
        page.route(exact, lambda r: held.append(r), times=1)
        with page.expect_request(exact):
            page.goto(entry + "&" + urlencode({"doc": ids[0]}))
        expect(page.locator("#results li a")).to_have_count(30)
        saved = held[0].fetch(max_redirects=0)
        try:
            assert saved.status == 200
            user = fixture.get(user_url).json()
            user["roles"] = roles[1:]
            assert fixture.put(user_url, data=user).ok
            deadline = time.monotonic() + 5
            while True:
                ctx = page.request.get(base+"/_session").json()["userCtx"]
                assert ctx["name"] == name
                if ctx["roles"] == roles[1:]:
                    break
                assert time.monotonic() < deadline
                time.sleep(.025)
            held[0].fulfill(response=saved)
            expect(page.locator("#account-status")).to_contain_text("session roles changed")
            expect(page.locator("#results")).to_be_empty()
            no_document_controls(page)
            assert page.request.get(api+"/_all_docs?limit=1").status == 403
            restored.evaluate("""delete document.hidden; document.dispatchEvent(new Event("visibilitychange"))""")
            expect(restored.locator("#account-status")).to_contain_text("session roles changed")
            expect(restored.locator("#document-json")).to_have_count(0)
            expect(restored.locator("#results")).to_be_empty()
            restored.close()
        finally:
            saved.dispose()
    finally:
        assert fixture.delete(user_url, params={"rev":fixture.get(user_url).json()["_rev"]}).ok


def exercise(page, fixture):
    assert page.request.post(base+"/_session",data={"name":member,"password":os.environ["DOE_TEST_PASSWORD"]}).ok
    browser_requests = []
    page.on("request",lambda r:browser_requests.append((r.method,r.url)))
    form = page.locator("#locate-document")
    field = form.get_by_role("textbox")
    find = form.get_by_role("button",name="List by prefix")
    results = page.locator("#results")

    def locate(value):
        field.fill(value)
        find.click()
        expect(field).to_have_value(value)
        expect(page.locator("#clear-prefix")).to_be_visible()

    page.goto(scope)
    expect(field).to_have_value("north:")
    count = len([r for r in browser_requests if "_all_docs" in r[1]])
    field.fill("south:")
    find.click()
    assert page.url == scope and not field.evaluate("e=>e.validity.valid")
    assert len([r for r in browser_requests if "_all_docs" in r[1]]) == count
    locate(prefix)
    expect(results.locator("li a")).to_have_text(ids[:30])
    ranges = [u for _,u in browser_requests if "_all_docs?" in u]
    q = parse_qs(urlsplit(ranges[-1]).query)
    assert "_partition/north/_all_docs?" in ranges[-1] and q["limit"] == ["31"]
    assert json.loads(q["startkey"][0])==prefix and json.loads(q["endkey"][0])==prefix[:-1]+'$'
    assert q["inclusive_end"] == ["false"] and "include_docs" not in q
    results.get_by_role("link",name="Next page").click()
    expect(results.locator("li a")).to_have_text(ids[30:])
    assert parse_qs(urlsplit(page.url).query)["from"]==[ids[30]]
    results.get_by_text(ids[-1],exact=True).click()
    expect(page.locator("#document-json")).to_contain_text("9007199254740993")
    assert parse_qs(urlsplit(page.url).query)["partition"]==["north"]
    page.get_by_role("link",name="Document list",exact=True).click()
    expect(results.locator("li a")).to_have_text(ids[30:])
    page.go_back()
    expect(page.locator("#detail-title")).to_have_text(ids[-1])
    page.goto(scope)
    locate("north:empty")
    expect(page.locator("#status")).to_contain_text("No matching")
    page.locator("#clear-prefix").click()
    expect(page.locator("#clear-prefix")).to_be_hidden()
    field.fill(ids[31])
    field.press("Enter")
    expect(page.locator("#document-json")).to_contain_text("9007199254740993")
    field.fill("north:missing")
    form.get_by_role("button",name="Open exact ID").click()
    expect(page.locator("#detail-status")).to_contain_text("not found",ignore_case=True)
    # These IDs sort after every live row in their respective populated scopes.
    for workspace, missing in [(scope, "north:\U0010ffffz"), (entry, "zz:after-last")]:
        page.goto(workspace + "&" + urlencode({"doc": missing}))
        expect(page.locator("#status")).to_have_text("No documents at or after the requested ID in this scope.")
        expect(page.locator("#detail-status")).to_contain_text("not found", ignore_case=True)
        expect(results.locator("li")).to_have_count(0)

    for workspace in (scope, entry):
        held = []
        selection = api + ("/_partition/north" if workspace == scope else "") + "/_all_docs?*include_docs=true*"
        page.route(selection, lambda route: held.append(route), times=1)
        with page.expect_request(selection):
            page.goto(workspace + "&" + urlencode({"prefix": prefix, "doc": ids[0]}))
        expect(results.locator("li a")).to_have_text(ids[:30])
        expect(page.locator("#clear-prefix")).to_be_visible()
        field.fill("north:private draft lookup")
        assert len(held) == 1
        no_document_controls(page)
        try:
            assert fixture.put(api+"/_security",data={"members":{"names":["different-member"]}}).ok
            with page.expect_response(lambda r: r.url == held[0].request.url) as denial:
                held[0].continue_()
            assert denial.value.status == 403
            if workspace == scope:
                expect(page.locator("#status")).to_contain_text("403")
            else:
                expect(page.locator("#detail-status")).to_contain_text("does not have access")
            no_document_controls(page)
            expect(form).to_be_hidden()
            expect(page.locator("#locate-id")).to_have_value("")
            clear = page.locator("#clear-prefix")
            expect(clear).to_be_hidden()
            assert clear.get_attribute("href") is None
            back = page.get_by_role("link", name="Document list", exact=True)
            assert parse_qs(urlsplit(back.get_attribute("href")).query) == parse_qs(urlsplit(workspace).query)
            expect(results.locator("a")).to_have_count(0)
            expect(page.locator("#document-json")).to_have_count(0)
        finally:
            assert fixture.put(api+"/_security",data={"members":{"names":[member]}}).ok

    for success_first in (False, True):
        denied_range(page, fixture, success_first)

    page.goto(entry)
    locate(prefix)
    expect(results.locator("li a")).to_have_count(30)
    page.screenshot(path=pictures/"locate-desktop.png")
    page.set_viewport_size({"width":360,"height":800})
    page.emulate_media(color_scheme="dark")
    field.focus()
    expect(field).to_be_focused()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    form.screenshot(path=pictures/"locate-mobile.png")

    # A trailing maximal scalar carries into the preceding colon.
    # The upper bound after U+D7FF skips surrogate code points.
    locate("north:\U0010ffff")
    expect(results.locator("li a")).to_have_text(["north:\U0010ffffx"])
    locate("north:\ud7ff")
    expect(results.locator("li a")).to_have_text(["north:\ud7ffx"])

    grant = grant_document_reader(fixture,base,db,member)
    try:
        assert fixture.put(api+"/_security",data={"members":{"names":["different-member"]}}).ok
        page.goto(entry)
        locate(prefix)
        expect(results.locator("li a")).to_have_count(30)
        page.goto(scope)
        expect(page.locator("#status")).to_contain_text("403")
        expect(form).to_be_hidden()
    finally:
        assert fixture.delete(grant,headers={"X-Couch-Persist":"false"}).ok
    page.goto(entry+"&prefix="+quote(prefix,safe=""))
    expect(page.locator("#status")).to_contain_text("access",ignore_case=True)
    expect(form).to_be_hidden()
    expect(results.locator("li")).to_have_count(0)
    count = len([r for r in browser_requests if "_all_docs" in r[1]])
    page.goto(scope+"&prefix=south")
    expect(page.locator("#status")).to_contain_text("Invalid document prefix")
    assert len([r for r in browser_requests if "_all_docs" in r[1]])==count
    changed_roles(page, fixture)
    assert all(m in ["GET","HEAD"] for m,_ in browser_requests)


with sync_playwright() as p:
    f=p.request.new_context(http_credentials={"username":os.environ["DOE_ADMIN_USER"],
        "password":os.environ["DOE_ADMIN_PASSWORD"],"origin":base,"send":"always"})
    assert f.put(api+"?q=1&n=1&partitioned=true").status==201
    try:
        assert f.put(api+"/_security",data={"members":{"names":[member]}}).ok
        docs=[{"_id":id,"n":9007199254740993} for id in ids+["north:\ud7ffx","north:\ue000x","north:\U0010ffffx","south:A","north:A/雪?%+$"]]
        r=f.post(api+"/_bulk_docs",data={"docs":docs});assert r.status==201 and all(o["ok"] for o in r.json())
        with p.chromium.launch(executable_path=os.getenv("CHROMIUM")) as browser:
            with browser.new_context(viewport={"width":1250,"height":880}) as context:
                exercise(context.new_page(), f)
    finally:
        assert f.delete(api).ok
print("PASS exact IDs, UTF-8 prefix bounds, scoped paging/history, standalone reader, denial, keyboard and 360px")
