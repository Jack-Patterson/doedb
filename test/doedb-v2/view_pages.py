"""Exercise native view offsets on a disposable partitioned database."""
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from fixtures import grant_document_reader

base = os.environ["DOE_TEST_URL"].rstrip("/")
db = "view-pages-" + uuid4().hex
api = base + "/" + db
member = os.environ["DOE_TEST_USER"]
pictures = Path(os.environ["DOE_SCREENSHOTS"])


def exercise(page, fixture):
    assert page.request.post(base + "/_session", data={
        "name": member, "password": os.environ["DOE_TEST_PASSWORD"]}).ok
    key = page.locator("#view-key")
    next_page, previous = page.locator("#next-view-page"), page.locator("#previous-view-page")
    pager, result = page.locator("#view-pages"), page.locator("#view-results")
    status = page.locator("#view-status")
    calls = []
    page.on("request", lambda r: calls.append((r.method, r.url)))

    def read(button, offset, expected, options):
        before = len([u for _, u in calls if "/_view/" in u])
        with page.expect_response(lambda r: r.url.startswith(endpoint + "?")) as event:
            button.press("Enter")
        response = event.value
        assert response.ok
        params = parse_qs(urlsplit(response.url).query)
        assert params == {k: [str(v)] for k, v in dict(options, skip=offset, limit=51).items()}
        rows = expected[offset:offset + 51]
        assert response.json()["rows"] == rows
        expect(result.locator("li")).to_have_count(min(50, len(rows)))
        assert [json.loads(pre) for pre in result.locator("li pre").all_text_contents()] == rows[:50]
        assert result.locator("details pre").text_content() == response.text()
        if len(rows) == 51:
            expect(result.locator("summary")).to_contain_text("lookahead")
        assert before + 1 == len([u for _, u in calls if "/_view/" in u])

    for scoped in [False, True]:
        page.goto(base + "/_utils/v2/?db=" + db + ("&partition=n" if scoped else ""))
        panel = page.locator("#views")
        panel.locator("summary").first.click()
        page.locator("#discover-views").click()
        design = "local" if scoped else "wide"
        page.locator("#named-view").select_option(label="_design/" + design + " · v" +
            (" (partition required)" if scoped else ""))
        endpoint = api + ("/_partition/n" if scoped else "") + "/_design/" + design + "/_view/v"
        run = page.locator("#run-view")
        options = {"reduce": "false", "key": " null "}
        key.fill(options["key"])
        expected = fixture.get(endpoint, params=options).json()["rows"]
        assert len(expected) == 110 and all(row == expected[0] for row in expected)
        read(run, 0, expected, options)
        read(next_page, 50, expected, options)
        expect(next_page).to_be_focused()
        read(next_page, 100, expected, options)
        expect(next_page).to_be_disabled()
        read(previous, 50, expected, options)
        page.set_viewport_size({"width": 360 if scoped else 1160, "height": 780})
        page.emulate_media(color_scheme="dark" if scoped else "light")
        expect(previous).to_be_focused()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        pager.scroll_into_view_if_needed()
        page.screenshot(path=pictures / ("pages-360-dark.png" if scoped else "pages-desktop.png"))

        page.locator("#view-filter").select_option("range")
        expect(pager).to_be_hidden()
        expect(result).to_be_empty()
        page.locator("#view-mode").select_option("group")
        page.locator("#view-direction").select_option("desc")
        start, end = page.locator("#view-start"), page.locator("#view-end")
        start.fill(" 105.00e0 ")
        end.fill("1")
        options = {"reduce": "true", "group": "true", "descending": "true",
                   "startkey": start.input_value(), "endkey": "1"}
        expected = fixture.get(endpoint, params=options).json()["rows"]
        assert len(expected) == 105 and expected[100]["key"] == 5
        assert expected[100]["value"] == (1 if scoped else 2)
        read(run, 0, expected, options)
        read(next_page, 50, expected, options)
        read(next_page, 100, expected, options)
        read(run, 0, expected, options)
        for n in (50, 1):
            start.fill(str(n))
            options["startkey"] = str(n)
            expected = fixture.get(endpoint, params=options).json()["rows"]
            assert len(expected) == n
            read(run, 0, expected, options)
            expect(pager).to_be_hidden()
        page.locator("#view-mode").select_option("total")
        run.click()
        expect(result.locator("li")).to_have_count(1)
        expect(pager).to_be_hidden()
        assert all(u.startswith(endpoint+"?") for _, u in calls if "/_view/" in u)
        calls.clear()

    # At page two, discard a held real response on cancel and on an input change.
    page.locator("#view-mode").select_option("map")
    page.locator("#view-filter").select_option("exact")
    page.locator("#view-direction").select_option("asc")
    key.fill("null")
    options = {"reduce": "false", "key": "null"}
    expected = fixture.get(endpoint, params=options).json()["rows"]
    for action in ["cancel", "edit", "close"]:
        read(run, 0, expected, options)
        held = []
        def hold(route):
            held.append(route)
            page.evaluate("window.heldPageRead = true")
        page.evaluate("window.heldPageRead = false")
        page.route(endpoint+"?*", hold, times=1)
        with page.expect_request(lambda r: r.url.startswith(endpoint+"?")):
            next_page.press("Enter")
        page.wait_for_function("window.heldPageRead")
        saved = held[0].fetch(max_redirects=0)
        try:
            assert saved.ok and parse_qs(urlsplit(saved.url).query)["skip"] == ["50"]
            if action == "cancel":
                page.locator("#cancel-view").press("Enter")
            elif action == "edit":
                key.fill("null ")
            else:
                panel.locator("summary").first.click()
            held[0].fulfill(response=saved)
            page.wait_for_load_state("networkidle")
            expect(result).to_be_empty()
            expect(pager).to_be_hidden()
        finally:
            saved.dispose()
        if action == "edit":
            key.fill("null")
    panel.locator("summary").first.click()
    page.locator("#discover-views").click()
    expect(page.locator("#named-view option")).to_have_count(1)
    key.fill("null")
    read(run, 0, expected, options)
    malformed = expected[:50] + [{"key": None, "id": "s:outside", "value": 1}]
    page.route(endpoint+"?*", lambda r: r.fulfill(json={"rows": malformed}), times=1)
    next_page.click()
    expect(status).to_contain_text("Could not read the view response")
    expect(result).to_be_empty()
    expect(pager).to_be_hidden()
    read(run, 0, expected, options)

    # A thousand displayed rows is the local browsing ceiling.
    key.fill('"cap"')
    run.click()
    expect(next_page).to_be_enabled()
    for offset in range(50, 1000, 50):
        next_page.press("Enter")
        expect(status).to_contain_text(f"Page {offset // 50 + 1} ·")
    expect(status).to_contain_text("1,000-row browsing limit")
    expect(next_page).to_be_disabled()
    seen = [u for _, u in calls if "/_view/" in u]
    next_page.press("Enter")
    assert seen == [u for _, u in calls if "/_view/" in u]
    assert parse_qs(urlsplit(seen[-1]).query)["skip"] == ["950"]

    # Going away retires old results and navigation, even on cached restoration.
    count = len(seen)
    page.goto(base+"/_utils/")
    page.go_back(wait_until="commit")
    expect(page.locator("#account-page")).to_be_visible()
    expect(pager).to_be_hidden()
    expect(result).to_be_empty()
    assert len([u for _, u in calls if "/_view/" in u]) == count
    assert page.evaluate("sessionStorage.getItem('test.pages.bfcache')") == "true"
    print("PASS Chromium restored the partition page from BFCache with previous results and navigation cleared")
    page.goto(base + "/_utils/v2/?db=" + db + "&partition=n")
    panel.locator("summary").first.click()
    page.locator("#discover-views").click()
    expect(page.locator("#named-view option")).to_have_count(1)
    key.fill("null")
    read(run, 0, expected, options)

    # The session still belongs to the same user after losing native DB membership.
    grant = grant_document_reader(fixture, base, db, member)
    try:
        assert fixture.put(api+"/_security", data={"members":{"names":["another-member"]}}).ok
        assert page.request.get(api+"/n:dups").ok
        with page.expect_response(lambda r: r.url.startswith(endpoint+"?")) as denied:
            next_page.press("Enter")
        assert denied.value.status == 403
        expect(status).to_contain_text("HTTP 403")
        expect(result).to_be_empty()
        expect(pager).to_be_hidden()
        expect(key).to_have_value("")
    finally:
        assert fixture.delete(grant, headers={"X-Couch-Persist":"false"}).ok
    assert not [m for m, _ in calls if m != "GET"]


with sync_playwright() as runtime:
    fixture = runtime.request.new_context(http_credentials={"username":os.environ["DOE_ADMIN_USER"],
        "password":os.environ["DOE_ADMIN_PASSWORD"],"origin":base,"send":"always"})
    assert fixture.put(api+"?q=1&n=1&partitioned=true").status == 201
    try:
        assert fixture.put(api+"/_security",data={"members":{"names":[member]}}).ok
        docs = [{"_id":"n:"+str(i), "k": i} for i in range(1,106)]
        docs.extend([{"_id":"n:dups","k":None}, {"_id":"s:other","k":5}, {"_id":"n:cap","k":"cap"}])
        assert all(v["ok"] for v in fixture.post(api+"/_bulk_docs",data={"docs":docs}).json())
        mapper = 'function(d){if("k" in d)for(var i=0;i<(d.k===null?110:d.k==="cap"?1005:1);i++)emit(d.k,1);}'
        for design,local in [("wide",False),("local",True)]:
            assert fixture.put(api+"/_design/"+design,data={"options":{"partitioned":local},
                "views":{"v":{"map":mapper,"reduce":"_count"}}}).ok
        with runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"),
                ignore_default_args=["--disable-back-forward-cache"]) as browser:
            context = browser.new_context()
            context.add_init_script("addEventListener('pageshow', e => sessionStorage.setItem('test.pages.bfcache', e.persisted))")
            exercise(context.new_page(), fixture)
            context.close()
    finally:
        assert fixture.delete(api).ok
        fixture.dispose()
print("PASS offset pages, duplicate emissions, descending groups, scope, lookahead, cancel and denial")
