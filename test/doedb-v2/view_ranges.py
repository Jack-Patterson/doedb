"""Run bounded named-view ranges on a disposable two-shard partitioned database."""
import os
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

base = os.environ["DOE_TEST_URL"].rstrip("/")
db = "ranges-" + uuid4().hex
api = base + "/" + db
location = base + "/_utils/v2/?db=" + db
pictures = Path(os.environ["DOE_SCREENSHOTS"])
member = "range-user-" + uuid4().hex
password = uuid4().hex
user_url = base + "/_users/org.couchdb.user:" + member
compound = ' [ "α #+/%", 2 ] '


def open_view(page, scoped=False):
    page.goto(location + ("&partition=n" if scoped else ""))
    page.locator("#views > summary").click()
    page.locator("#discover-views").click()
    design = "local" if scoped else "wide"
    picker = page.locator("#named-view")
    picker.select_option(label="_design/" + design + " · readings" + (" (partition required)" if scoped else ""))
    page.locator("#view-filter").select_option("range")
    return api + ("/_partition/n" if scoped else "") + "/_design/" + design + "/_view/readings"


def check(page, url, start="", end="", descending=False, inclusive=True, mode="map", status=200):
    page.locator("#view-mode").select_option(mode)
    page.locator("#view-direction").select_option("desc" if descending else "asc")
    page.locator("#view-start").fill(start)
    page.locator("#view-end").fill(end)
    if end:
        page.locator("#view-include-end").set_checked(inclusive)
    else:
        expect(page.locator("#view-include-end")).to_be_disabled()
    with page.expect_response(lambda r: r.url.startswith(url + "?")) as received:
        page.locator("#run-view").press("Enter")
    response = received.value
    assert response.status == status and response.request.method == "GET"
    params = {"limit": ["1" if mode == "total" else "51"], "reduce": ["false" if mode == "map" else "true"]}
    if mode != "total":
        params["skip"] = ["0"]
    if start:
        params["startkey"] = [start]
    if end:
        params["endkey"] = [end]
    if descending:
        params["descending"] = ["true"]
    if end and not inclusive:
        params["inclusive_end"] = ["false"]
    if mode == "group":
        params["group"] = ["true"]
    assert parse_qs(urlsplit(response.url).query) == params
    result = page.locator("#view-results")
    if status != 200:
        expect(page.locator("#view-status")).to_contain_text("400")
        assert response.json()["error"] == "query_parse_error"
        return
    rows = response.json()["rows"]
    expect(result.locator("li")).to_have_count(len(rows))
    assert result.locator("details pre").text_content() == response.text()
    return rows


def exercise(page, admin):
    assert page.request.post(base + "/_session", data={"name": member, "password": password}).ok
    requests = []
    page.on("request", lambda r: requests.append((r.method, r.url)))
    for scoped in [False, True]:
        url = open_view(page, scoped)
        before = len(requests)
        count = 3 if scoped else 4
        assert check(page, url, " 1.000e0 ", "2", mode="group") == [
            {"key": 1, "value": count}, {"key": 2, "value": 1}]
        assert check(page, url, "2", "1", True, mode="total") == [{"key": None, "value": count+1}]
        expected = ["n:a", "n:a", "n:b"] + ([] if scoped else ["s:a"])
        assert [r["id"] for r in check(page, url, "1", "2", inclusive=False)] == expected
        assert [r["id"] for r in check(page, url, "2", "1", True, False)] == ["n:two"]
        assert [r["id"] for r in check(page, url, end="null")] == ["n:null"]
        assert len(check(page, url)) > count
        for k, document in [(compound, "n:array"), ('"1"', "n:string"), ("9007199254740992", "n:big")]:
            assert [r["id"] for r in check(page, url, k, k)] == [document]
        assert check(page, url, "9007199254740993", "9007199254740993") == []
        check(page, url, "2", "1", status=400)
        panel = page.locator("#views")
        start, end = panel.locator("#view-start"), panel.locator("#view-end")
        run = panel.locator("#run-view")
        n = len(requests)
        for field, invalid in [(start, "[1,"), (end, "\u00a0")]:
            start.fill("")
            field.fill(invalid)
            run.press("Enter")
            expect(field).to_be_focused()
            expect(panel.locator("#view-status")).to_contain_text("valid JSON key")
            assert len(requests) == n
        check(page, url, "2", "1", True, mode="group")
        if scoped:
            page.set_viewport_size({"width":360,"height":780})
            page.emulate_media(color_scheme="dark")
        expect(run).to_be_focused()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        panel.screenshot(path=pictures / ("range-dark-360.png" if scoped else "range-desktop.png"))
        assert all(u.startswith(url+"?") for _,u in requests[before:] if "/_view/" in u)

        # Keep an actual authorized response in transit and cancel at the UI.
        def hold(route):
            held.append(route)
            page.evaluate("window.rangeReadHeld = true")
        held = []
        page.route(url + "?*", hold, times=1)
        run.press("Enter")
        page.wait_for_function("window.rangeReadHeld")
        saved = held[0].fetch(max_redirects=0)
        try:
            assert saved.status == 200
            panel.get_by_role("button", name="Cancel read").press("Enter")
            expect(run).to_be_focused()
            held[0].fulfill(response=saved)
            page.wait_for_load_state("networkidle")
            expect(panel.locator("#view-results")).to_be_empty()
            expect(panel.locator("#view-status")).to_have_text("Read canceled.")
        finally:
            saved.dispose()

    url = open_view(page)
    docs = [{"_id":"n:page-"+str(i), "k":9} for i in range(55)]
    assert all(row["ok"] for row in admin.post(api+"/_bulk_docs", data={"docs":docs}).json())
    page.locator("#view-start").fill("9")
    page.locator("#view-end").fill("9")
    page.locator("#run-view").click()
    expect(page.locator("#next-view-page")).to_be_enabled()
    def drop_role(route):
        saved = route.fetch(max_redirects=0)
        try:
            assert saved.ok and len(saved.json()["rows"]) == 5
            user = admin.get(user_url).json()
            user["roles"] = []
            assert admin.put(user_url, data=user).ok
            deadline = time.monotonic() + 5
            while True:
                ctx = page.request.get(base+"/_session").json()["userCtx"]
                assert ctx["name"] == member
                if not ctx["roles"]:
                    break
                assert time.monotonic() < deadline
                time.sleep(.025)
            route.fulfill(response=saved)
        finally:
            saved.dispose()
    page.route(url + "?*", drop_role, times=1)
    page.locator("#next-view-page").press("Enter")
    expect(page.locator("#account-status")).to_contain_text("session roles changed")
    expect(page.locator("#view-results")).to_be_empty()
    expect(page.locator("#view-pages")).to_be_hidden()
    assert not page.locator("#named-view option").count()
    assert page.request.get(url+"?limit=1").status == 403
    assert all(method == "GET" for method,_ in requests)


with sync_playwright() as runtime:
    admin = runtime.request.new_context(http_credentials={"username": os.environ["DOE_ADMIN_USER"],
        "password": os.environ["DOE_ADMIN_PASSWORD"], "origin": base, "send": "always"})
    assert admin.put(user_url, data={"name":member,"password":password,"roles":["range-team"],"type":"user"}).ok
    try:
        assert admin.put(api + "?q=2&n=1&partitioned=true").status == 201
        try:
            assert admin.get(api).json()["cluster"]["q"] == 2
            assert admin.put(api+"/_security",data={"members":{"roles":["range-team"]}}).ok
            keys = {"n:a":1,"n:b":1,"s:a":1,"n:two":2,"n:null":None,"n:big":9007199254740992,
                    "n:string":"1","n:array":["α #+/%",2]}
            rows = admin.post(api+"/_bulk_docs",data={"docs":[{"_id":i,"k":k} for i,k in keys.items()]})
            assert rows.ok and all(v["ok"] for v in rows.json())
            mapper = 'function(d){if ("k" in d){emit(d.k,1);if(d._id==="n:a")emit(d.k,1);}}'
            for design, local in [("wide",False),("local",True)]:
                assert admin.put(api+"/_design/"+design,data={"options":{"partitioned":local},
                    "views":{"readings":{"map":mapper,"reduce":"_count"}}}).ok
            with runtime.chromium.launch(executable_path=os.getenv("CHROMIUM")) as browser:
                exercise(browser.new_page(viewport={"width":1160,"height":800}), admin)
                page = browser.new_page(http_credentials={"username":os.environ["DOE_ADMIN_USER"],
                    "password":os.environ["DOE_ADMIN_PASSWORD"],"origin":base})
                # Authenticate explicitly, including where a public static page has not challenged Basic.
                assert page.request.post(base+"/_session",data={"name":os.environ["DOE_ADMIN_USER"],
                    "password":os.environ["DOE_ADMIN_PASSWORD"]}).ok
                assert len(check(page, open_view(page), "1", "1")) == 4
        finally:
            assert admin.delete(api).ok
    finally:
        assert admin.delete(user_url, params={"rev":admin.get(user_url).json()["_rev"]}).ok
        admin.dispose()
print("PASS native range wire parameters, map and grouped/total reductions, both scopes, typed bounds, cancellation and role retirement")
