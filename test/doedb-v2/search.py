"""Optional Clouseau integration on a disposable loopback release. See README."""
import json
import os
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import quote, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from remove_view import login


def exercise(pw, cleanup, base, unavailable):
    admin = pw.request.new_context(max_redirects=0)
    cleanup.callback(admin.dispose)
    login(admin, base, "DOE_ADMIN")
    member = os.environ["DOE_TEST_USER"]
    design, index = "shelf #雪", "by/item %"
    design_path = "/_design/" + quote(design, safe="")
    suffix = design_path + "/_search/" + quote(index, safe="")
    definition = 'function(d){if(d.text){index("text",d.text,{store:true});index("weight",d.weight,{store:true});}}'

    def database(partitioned=False, members=None):
        name = "fulltext-" + uuid4().hex
        root = base + "/" + name
        assert admin.put(root + "?q=2&n=1" + ("&partitioned=true" if partitioned else "")).status == 201
        cleanup.callback(admin.delete, root)
        assert admin.put(root + "/_security", data={"members":{"names": [member] if members is None else members}}).ok
        assert admin.put(root + design_path, data={"indexes": {index: {"index": definition}}}).ok
        return name, root

    browse = pw.chromium.launch(executable_path=os.getenv("CHROMIUM"), ignore_default_args=["--disable-back-forward-cache"])
    cleanup.callback(browse.close)
    page = browse.new_page(viewport={"width":1120, "height":820})
    page.add_init_script("addEventListener('pageshow',e=>{if(e.persisted)sessionStorage.setItem('search-cache','yes')})")
    login(page.request, base, "DOE_TEST")
    traffic = []
    page.on("request", lambda request: traffic.append((request.method, request.url)))
    el = lambda key: page.locator("#search-" + key)
    designs = page.locator("#designs")
    status = el("status")

    def open_index(name, scope):
        page.goto(base + "/_utils/v2/?db=" + name)
        summary = designs.locator(":scope > summary")
        expect(summary).to_be_visible()
        summary.press("Enter")
        page.locator("#design-list").press("Enter")
        expect(page.locator("#design-choice option")).to_have_count(1)
        page.locator("#design-read").press("Enter")
        expect(el("panel")).to_be_visible()
        el("panel").locator("summary").press("Enter")
        el("index").select_option(index)
        el("scope").select_option(scope)

    def run(endpoint, query, part=None, expected=200):
        el("query").fill(query)
        if part is not None:
            el("partition").fill(part)
        body = {"q":query, "limit":25, "include_docs":False}
        if part is not None:
            body["partition"] = part
        with page.expect_response(lambda r: r.url == endpoint) as sent:
            el("run").press("Enter")
        response = sent.value
        assert response.request.method == "POST" and response.request.post_data_json == body
        assert response.status == expected, response.status
        if expected != 200:
            expect(status).to_contain_text("HTTP " + str(expected))
            assert not el("hits").locator("li").count()
            return []
        direct = page.request.post(endpoint, data=body)
        assert direct.ok and direct.json()["rows"] == response.json()["rows"]
        result = response.json()
        expect(status).to_contain_text(str(result["total_rows"]) + " matching hits")
        assert el("hits").locator("li code").all_text_contents() == [r["id"] for r in result["rows"]]
        assert [json.loads(text) for text in el("hits").locator("pre").all_text_contents()] == [r["fields"] for r in result["rows"]]
        return result["rows"]

    db, root = database()
    endpoint = root + suffix
    assert admin.post(root + "/_bulk_docs",data={"docs":[
        {"_id":"item/%02d 雪" % n, "text":"orchard", "weight":n,"private":"fixture-unindexed"}
        for n in range(31)]}).ok
    open_index(db, "global")
    el("run").press("Enter")
    expect(status).to_contain_text("enter a query")
    assert not any("/_search/" in url for _,url in traffic)
    if unavailable:
        run(endpoint, "text:orchard", expected=503)
        expect(status).to_contain_text("optional search service is unavailable")
        print("PASS real offline peer / native 503 and browser unavailable state.")
        return

    assert len(run(endpoint, "text:orchard")) == 25
    assert len(run(endpoint, "weight:[3 TO 5]")) == 3
    assert not run(endpoint, "text:missing")
    run(endpoint, 'text:"', expected=400)
    assert "Lexical error" not in status.text_content()
    assert len(run(endpoint, "weight:[3 TO 5]")) == 3
    assert "fixture-unindexed" not in el("panel").text_content()
    assert not any(method != "GET" and url.startswith(root + "/") and url != endpoint for method,url in traffic)

    shots = Path(os.environ["DOE_SCREENSHOTS"])
    for width, theme in [(1120,"light"), (360,"dark")]:
        page.set_viewport_size({"width":width, "height":800})
        page.emulate_media(color_scheme=theme)
        el("panel").scroll_into_view_if_needed()
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        el("panel").screenshot(path=shots / ("fulltext-" + theme + ".png"))

    def controlled(wire):
        page.route(endpoint, lambda route: route.fulfill(content_type="application/json", body=wire),times=1)
        el("run").press("Enter")

    controlled('{"total_rows":9007199254740993,"bookmark":null,"rows":[{"id":"wide","order":[1],"fields":{"n":9007199254740993,"e":1.20e-3}}]}')
    expect(status).to_contain_text("9007199254740993 matching hits")
    assert el("hits").locator("pre").text_content() == '{"n":9007199254740993,"e":1.20e-3}'
    for wire in ['{"total_rows":1,"rows":[],"\\u0072ows":[],"bookmark":null}',
                 '{"total_rows":0,"bookmark":null,"rows":[],"doc":"fixture-private"}',
                 '{"a":"' + 'x'*262144 + '"}']:
        controlled(wire)
        expect(status).to_contain_text("Could not verify")
        assert not el("hits").locator("li").count() and "fixture-private" not in status.text_content()
    run(endpoint, "weight:[3 TO 5]")
    page.goto(base + "/_up")
    page.go_back(wait_until="commit")
    page.wait_for_function("sessionStorage.getItem('search-cache')==='yes'")
    expect(el("panel")).to_be_hidden()
    assert not el("hits").text_content() and not el("query").input_value()

    partdb, partroot = database(partitioned=True)
    pk = "north %雪"
    assert admin.post(partroot + "/_bulk_docs", data={"docs":[{"_id":p+":a", "text":"orchard","weight":1}
                                                               for p in [pk, "south"]]}).ok
    open_index(partdb, "partition")
    assert [r["id"] for r in run(partroot + suffix, "text:orchard", part=pk)] == [pk + ":a"]
    el("scope").select_option("global")
    run(partroot + suffix, "text:orchard", expected=400)
    el("scope").select_option("partition")
    el("partition").fill(pk)
    controlled_part = '{"total_rows":1,"bookmark":null,"rows":[{"id":"south:a","fields":{},"order":[]}]}'
    page.route(partroot + suffix, lambda route:route.fulfill(content_type="application/json",body=controlled_part),times=1)
    el("run").click()
    expect(status).to_contain_text("Could not verify")
    page.goto(base + "/_utils/v2/?db=" + partdb + "&partition=south")
    expect(page.locator("#views")).to_be_visible()
    expect(el("panel")).to_be_hidden()

    open_index(db, "global")
    el("query").fill("text:orchard")
    def switched(route):
        result = route.fetch(max_redirects=0)
        assert result.ok
        login(page.request, base, "DOE_ADMIN")
        route.fulfill(response=result)
    page.route(endpoint, switched, times=1)
    el("run").click()
    expect(page.locator("#account-status")).to_contain_text("account changed")
    assert not el("hits").text_content()
    open_index(db, "global")
    assert len(run(endpoint, "weight:[3 TO 5]")) == 3

    # Hold an authorized reply, then cancel. There is no automatic retry.
    held = []
    def hold(route):
        held.append((route, route.fetch(max_redirects=0)))
        page.evaluate("window.searchHeld = true")
    page.route(endpoint, hold, times=1)
    el("run").click()
    page.wait_for_function("window.searchHeld === true")
    expect(el("cancel")).to_be_visible()
    el("cancel").press("Enter")
    expect(status).to_have_text("Search canceled.")
    assert len(held)==1 and held[0][1].ok
    held[0][0].fulfill(response=held[0][1])
    assert not el("hits").text_content()

    report = page.request.get(base + "/_session").json()
    report["userCtx"]["roles"].append("synthetic-added-role")
    def changed_role(route):
        result = route.fetch(max_redirects=0)
        assert result.ok
        page.route(base + "/_session",lambda req: req.fulfill(json=report),times=1)
        route.fulfill(response=result)
    page.route(endpoint, changed_role, times=1)
    el("run").click()
    expect(page.locator("#account-status")).to_contain_text("roles changed")
    assert not el("hits").text_content()

    # Separate never-admitted account at this database. No access was revoked.
    denied, deniedroot = database(members=["separate-fixture-member"])
    login(page.request,base,"DOE_TEST")
    assert page.request.post(deniedroot + suffix, data={"q":"text:orchard","limit":25}).status == 403
    page.goto(base + "/_utils/v2/?db=" + denied)
    expect(page.locator("#status")).to_have_text("This session does not have access to this resource.")
    expect(el("panel")).to_be_hidden()
    assert not any(url.startswith(deniedroot) and "/_search/" in url for _,url in traffic)
    print("PASS native member/admin global and partition hits, 25 of 31, numeric range/fields, Unicode paths, syntax error, never-admitted denial, stale/cancel/BFCache, bounded malformed/wide responses, light desktop and dark 360.")


if __name__ == "__main__":
    base = os.environ["DOE_TEST_URL"].rstrip("/")
    if urlsplit(base).hostname not in ("127.0.0.1","::1"):
        raise ValueError("Use the disposable loopback fixture.")
    with sync_playwright() as pw, ExitStack() as cleanup:
        exercise(pw, cleanup, base, os.getenv("DOE_SEARCH_OFF") == "1")
