"""Strict pins from a deliberately opened native index inventory, on a disposable server."""
import json
import os
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from fixtures import grant_document_reader


def login(ctx, base, profile):
    assert ctx.post(base + "/_session", data={"name": os.environ[profile + "_USER"],
                    "password": os.environ[profile + "_PASSWORD"]}).ok


def exercise(runtime, base, stack):
    admin = runtime.request.new_context(max_redirects=0)
    stack.callback(admin.dispose)
    login(admin, base, "DOE_ADMIN")
    name = "pin-" + uuid4().hex
    db = base + "/" + name
    assert admin.put(db + "?q=2&n=1&partitioned=true").status == 201
    stack.callback(admin.delete, db)
    assert admin.get(db).json()["cluster"]["q"] == 2
    member = os.environ["DOE_TEST_USER"]
    assert admin.put(db + "/_security", data={"members": {"names": [member]}}).ok
    docs = [{"_id": f"{p}:{i:02}", "batch": "run", "score": i, "bookmark": "nested", "wide": 9007199254740993}
            for p in ("west", "east") for i in range(40)]
    assert all("rev" in r for r in admin.post(db + "/_bulk_docs", data={"docs": docs}).json())
    for scope in ("global", "local"):
        for kind, fields in [("broad", ["batch"]), ("selective", ["batch", "score"])]:
            response = admin.post(db + "/_index", data={"index": {"fields": fields}, "name": "by-reading",
                                  "ddoc": scope + "-" + kind, "type": "json", "partitioned": scope == "local"})
            assert response.ok and response.json()["result"] == "created"

    browser = runtime.chromium.launch(executable_path=os.environ.get("CHROMIUM"),
                                      ignore_default_args=["--disable-back-forward-cache"])
    stack.callback(browser.close)
    page = browser.new_page(viewport={"width": 1160, "height": 820})
    page.add_init_script("addEventListener('pageshow', e => { if(e.persisted) window.pinRestored = true; });")
    login(page.request, base, "DOE_TEST")
    entry = base + "/_utils/v2/?db=" + name
    traffic = []
    page.on("request", lambda r: traffic.append((r.method, r.url)))
    el = lambda ident: page.locator("#" + ident)
    editor, choice = el("query"), el("pin-choice")
    raw = ('{"selector":{"batch":"run","score":{"$gte":38},"bookmark":"nested","wide":9007199254740993,'
           '"score":{"$gte":38}},"execution_stats":true,"limit":20,"bookmark":"old-page",'
           '"allow_fallback":true,"use_index":["old","old"]}')

    def choose(scope, kind):
        pair = ["_design/" + scope + "-" + kind, "by-reading"]
        choice.select_option(label=json.dumps(pair, separators=(",", ":")))
        el("pin-preview").press("Enter")
        expect(el("pin-json")).to_be_focused()
        return pair

    def open_inventory():
        el("explain").locator(":scope > summary").click()
        with page.expect_response(db + "/_index"):
            el("pin-open").press("Enter")
        expect(choice).to_be_enabled()

    for scope, suffix in [("global", ""), ("local", "/_partition/west")]:
        page.goto(entry + ("&partition=west" if suffix else ""))
        expect(el("indexes")).to_be_visible()
        open_inventory()
        expect(choice.locator("option")).to_have_count(3)
        expected = sorted(d["_id"] for d in docs if d["score"] >= 38 and (not suffix or d["_id"].startswith("west:")))
        examined = {}
        for kind in ("broad", "selective"):
            editor.fill(raw)
            initial = len(traffic)
            pair = choose(scope, kind)
            expect(el("pin-question")).to_contain_text("removes the top-level bookmark")
            wire = el("pin-json").text_content()
            assert wire.count('"score"') == 2 and '9007199254740993' in wire
            assert json.loads(wire)["selector"]["bookmark"] == "nested" and "bookmark" not in json.loads(wire)
            assert editor.input_value() == raw
            el("pin-apply").press("Enter")
            expect(editor).to_be_focused()
            assert editor.input_value() == wire and len(traffic) == initial
            assert json.loads(wire)["use_index"] == pair and json.loads(wire)["allow_fallback"] is False
            with page.expect_response(db + suffix + "/_explain") as explained:
                el("plan").press("Enter")
            assert explained.value.ok and explained.value.json()["index"]["ddoc"] == pair[0]
            with page.expect_response(db + suffix + "/_find") as found:
                el("run-query").press("Enter")
            assert found.value.ok and found.value.request.post_data == wire
            report = found.value.json()
            expect(el("find-status")).to_contain_text(str(len(expected)) + " matches.")
            assert sorted(d["_id"] for d in report["docs"]) == expected
            assert [u for m, u in traffic[initial:] if m == "POST"] == [db + suffix + "/_explain", db + suffix + "/_find"]
            stats = report["execution_stats"]
            examined[kind] = stats["total_keys_examined"]
            print(scope, kind, expected, "keys/docs/results", *(stats[k] for k in
                  ("total_keys_examined", "total_docs_examined", "results_returned")))
        assert examined["broad"] > examined["selective"]
        editor.fill(raw.replace('"limit":20', '"limit":1'))
        choose(scope, "broad")
        el("pin-apply").click()
        el("run-query").click()
        expect(el("more-matches")).to_be_visible()
        choose(scope, "selective")
        el("pin-apply").click()
        expect(el("more-matches")).to_be_hidden()
        expect(el("find-results")).to_be_empty()

    for bad in ['{"selector":{}, "a":1,"\\u0061":2}', '{"selector":{},"limit":1,"partition":"east"}',
                '{"selector":{},"limit":9007199254740993}', '{']:
        editor.fill(bad)
        initial = len(traffic)
        el("pin-preview").click()
        expect(el("pin-review")).to_be_hidden()
        assert editor.input_value() == bad and len(traffic) == initial
    editor.fill(raw)
    choose("local", "selective")
    editor.fill('{"selector":{"changed":true},"limit":5}')
    expect(el("pin-review")).to_be_hidden()
    choose("local", "selective")
    editor.evaluate("t => t.value = '{}'")
    el("pin-apply").click()
    assert editor.input_value() == "{}"
    expect(el("pin-review")).to_be_hidden()

    editor.fill(raw)
    choose("local", "selective")
    screenshots = Path(os.environ["DOE_SCREENSHOTS"])
    screenshots.mkdir(parents=True, exist_ok=True)
    for label, width, scheme in [("desktop", 1160, "light"), ("mobile", 360, "dark")]:
        page.set_viewport_size({"width": width, "height": 820})
        page.emulate_media(color_scheme=scheme)
        el("index-pin").scroll_into_view_if_needed()
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        el("index-pin").screenshot(path=screenshots / ("index-pin-" + label + ".png"))
    el("pin-apply").click()
    assert admin.delete(db + "/_index/_design/local-selective/json/by-reading").ok
    with page.expect_response(db + "/_partition/west/_find") as rejected:
        el("run-query").click()
    assert rejected.value.status == 400 and rejected.value.json()["error"] == "invalid_index"
    expect(el("find-results").locator("li")).to_have_count(0)
    print("Stale strict index", rejected.value.status, rejected.value.json()["error"])

    # A native use_index pair cannot discriminate a JSON/text name collision.
    page.goto(entry)
    open_inventory()
    same = admin.get(db + "/_index").json()
    json_row = next(row for row in same["indexes"] if row["ddoc"] == "_design/global-selective")
    same["indexes"].append({**json_row, "type": "text"})
    same["total_rows"] += 1
    page.route(db + "/_index", lambda route: route.fulfill(json=same), times=1)
    el("refresh-indexes").click()
    expect(choice.locator("option")).to_have_count(2)
    assert "global-selective" not in choice.inner_text()
    same["total_rows"] += 1
    page.route(db + "/_index", lambda route: route.fulfill(json=same), times=1)
    el("refresh-indexes").click()
    expect(el("pin-status")).to_contain_text("complete index inventory")
    expect(choice).to_be_disabled()
    el("refresh-indexes").click()
    expect(choice).to_be_enabled()
    editor.fill(raw)
    choose("global", "broad")
    initial = len(traffic)
    el("indexes").locator(":scope > summary").press("Enter")
    el("indexes").locator(":scope > summary").press("Enter")
    expect(el("pin-json")).to_be_empty()
    expect(el("pin-preview")).to_be_disabled()
    assert len(traffic) == initial and editor.input_value() == raw

    # The actual allowed inventory response arrives; the final session check
    # reports the same name with an additional role. Publish no choices.
    session_url = base + "/_session"
    session = page.request.get(session_url).json()
    session["userCtx"]["roles"].append("fixture-extra-role")

    def changed_role(route):
        response = route.fetch(max_redirects=0)
        assert response.ok
        page.route(session_url, lambda check: check.fulfill(json=session), times=1)
        route.fulfill(response=response)
    page.route(db + "/_index", changed_role, times=1)
    el("refresh-indexes").click()
    expect(el("account-status")).to_contain_text("previous workspace is closed")
    expect(choice.locator("option")).to_have_count(0)
    page.goto(entry)
    open_inventory()
    editor.fill(raw)
    choose("global", "broad")
    page.goto(base + "/_up")
    login(page.request, base, "DOE_ADMIN")
    page.go_back(wait_until="commit")
    expect(el("account-status")).to_contain_text("previous workspace is closed")
    assert page.evaluate("window.pinRestored") is True
    expect(el("pin-json")).to_be_empty()
    expect(choice.locator("option")).to_have_count(0)

    restricted = name + "-read"
    url = base + "/" + restricted
    assert admin.put(url + "?q=1&n=1").status == 201
    stack.callback(admin.delete, url)
    assert admin.put(url + "/_security", data={"members": {"names": ["other-fixture"]}}).ok
    grant = grant_document_reader(admin, base, restricted, member)
    stack.callback(admin.delete, grant, headers={"X-Couch-Persist": "false"})
    login(page.request, base, "DOE_TEST")
    page.goto(base + "/_utils/v2/?db=" + restricted)
    with page.expect_response(url + "/_index") as denied:
        el("indexes").locator(":scope > summary").click()
    assert denied.value.status == 403
    expect(el("inventory-status")).to_contain_text("HTTP 403")
    expect(choice).to_be_disabled()
    print("PASS scoped pin preparation, manual runs, draft and lifecycle guards, native reader denial.")


if __name__ == "__main__":
    base = os.environ["DOE_TEST_URL"].rstrip("/")
    if urlsplit(base).hostname not in ("127.0.0.1", "::1"):
        raise ValueError("Use a disposable loopback listener.")
    with sync_playwright() as runtime, ExitStack() as stack:
        exercise(runtime, base, stack)
