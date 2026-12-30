"""Native Mango statistics on two shards of a disposable single-node database."""
import json
import os
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def login(ctx, base, profile):
    name = os.environ[profile + "_USER"]
    password = os.environ[profile + "_PASSWORD"]
    assert ctx.post(base + "/_session", data={"name": name, "password": password}).ok
    assert ctx.get(base + "/_session").json()["userCtx"]["name"] == name


def exercise(runtime, base, stack):
    setup = runtime.request.new_context(max_redirects=0)
    stack.callback(setup.dispose)
    login(setup, base, "DOE_ADMIN")
    db = "find-stats-" + uuid4().hex
    url = base + "/" + db
    assert setup.put(url + "?q=2&n=1&partitioned=true").status == 201
    stack.callback(setup.delete, url)
    assert setup.get(url).json()["cluster"]["q"] == 2
    assert setup.put(url + "/_security", data={"members": {"names": [os.environ["DOE_TEST_USER"]]}}).ok
    docs = [{"_id": f"{part}:{i:03d}", "batch": "run", "score": i}
            for part in ["west", "east"] for i in range(120)]
    assert all("rev" in r for r in setup.post(url + "/_bulk_docs", data={"docs": docs}).json())
    for scope in ["global", "local"]:
        for idx, fields in [("broad", ["batch"]), ("selective", ["batch", "score"])]:
            resp = setup.post(url + "/_index", data={"ddoc": scope + "-" + idx, "name": idx,
                              "index": {"fields": fields}, "type": "json", "partitioned": scope == "local"})
            assert resp.ok and resp.json()["result"] == "created"

    browser = runtime.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
    stack.callback(browser.close)
    page = browser.new_page(viewport={"width": 1150, "height": 820})
    login(page.request, base, "DOE_TEST")
    requests = []
    page.on("request", lambda r: requests.append((r.method, r.url)) if r.method != "GET" else None)
    entry = base + "/_utils/v2/?" + urlencode({"db": db})
    panel = page.locator("#explain")
    editor = panel.locator("#query")
    output = panel.locator("#find-results")
    stats = output.locator(".execution-stats")
    more = panel.locator("#more-matches")
    status = panel.locator("#find-status")
    run = panel.locator("#run-query")
    labels = {"total_keys_examined": "Index keys examined", "total_docs_examined": "Documents examined",
              "total_quorum_docs_examined": "Quorum documents examined", "results_returned": "Results returned",
              "execution_time_ms": "Server execution time (ms)"}

    def open_panel(target):
        page.goto(target)
        panel.locator("summary").click()

    def read(body, next_page=False):
        if not next_page:
            editor.fill(body)
        before = len(requests)
        with page.expect_response(endpoint) as received:
            (more if next_page else run).press("Enter")
        response = received.value
        assert response.ok and requests[before:] == [("POST", endpoint)]
        if not next_page:
            assert response.request.post_data == body
        return json.loads(response.text(), parse_float=str, parse_int=str)

    def check_stats(report):
        expect(stats.locator("dd")).to_have_count(5)
        for key, label in labels.items():
            row = stats.locator("dl div").filter(has=page.get_by_text(label, exact=True))
            expect(row.locator("dd")).to_have_text(report[key])
        expect(stats).to_contain_text("this Find page")

    for scope, suffix in [("global", ""), ("local", "/_partition/west")]:
        endpoint = url + suffix + "/_find"
        open_panel(entry + ("&partition=west" if suffix else ""))
        expected = sorted(f"{part}:{i:03d}" for i in range(116, 120) for part in (["west"] if suffix else ["west", "east"]))
        observed = {}
        for idx in ["broad", "selective"]:
            query = {"selector": {"batch": "run", "score": {"$gte": 116}}, "use_index": [scope + "-" + idx, idx],
                     "fields": ["_id", "score"], "limit": 20, "execution_stats": True}
            body = json.dumps(query)
            r = read(body)
            expect(status).to_contain_text(f"{len(expected)} matches.")
            assert expected == sorted(d["_id"] for d in r["docs"]) == sorted(output.locator("li a").all_text_contents())
            check_stats(r["execution_stats"])
            observed[idx] = int(r["execution_stats"]["total_keys_examined"])
            # An independent fixture check confirms which index Explain proposed.
            plan = setup.post(url + suffix + "/_explain", data=query)
            assert plan.ok and plan.json()["index"]["name"] == idx
        assert observed["broad"] > observed["selective"]
        for enabled in [False, None]:
            if enabled is False:
                query["execution_stats"] = False
            else:
                del query["execution_stats"]
            response = read(json.dumps(query))
            assert "execution_stats" not in response
            expect(status).to_contain_text(f"{len(expected)} matches.")
            expect(stats).to_have_count(0)

    # Each bookmark fetch publishes its own values. Old statistics clear while waiting.
    endpoint = url + "/_find"
    open_panel(entry)
    query.update(use_index=["global-selective", "selective"], limit=5, execution_stats=True)
    body = json.dumps(query, indent=1)
    first = read(body)
    check_stats(first["execution_stats"])
    expect(more).to_be_visible()
    def intercept(held):
        def handler(route):
            actual = route.fetch(max_redirects=0)
            assert actual.status == 200
            held.append((route, actual))
            page.evaluate("window.findReplyHeld = true")
        page.evaluate("window.findReplyHeld = false")
        page.route(endpoint, handler, times=1)
    held = []
    intercept(held)
    more.press("Enter")
    page.wait_for_function("window.findReplyHeld")
    expect(stats).to_have_count(0)
    expect(status).to_have_text("Reading matches…")
    route, actual = held.pop()
    second = json.loads(actual.text(), parse_float=str, parse_int=str)
    assert json.loads(route.request.post_data)["bookmark"] == first["bookmark"]
    route.fulfill(response=actual)
    expect(status).to_have_text("Page 2 · 3 matches.")
    check_stats(second["execution_stats"])
    assert first["execution_stats"]["results_returned"] == "5" and second["execution_stats"]["results_returned"] == "3"

    shots = Path(os.environ["DOE_SCREENSHOTS"])
    shots.mkdir(parents=True, exist_ok=True)
    panel.scroll_into_view_if_needed()
    stats.screenshot(path=shots / "find-stats-desktop.png")
    page.set_viewport_size({"width": 360, "height": 760})
    page.emulate_media(color_scheme="dark")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    stats.screenshot(path=shots / "find-stats-mobile.png")

    # A controlled native-shaped response permits lexical checks beyond JS's safe integer.
    def controlled(tail):
        page.route(endpoint, lambda r: r.fulfill(content_type="application/json",
                   body='{"docs":[{"_id":"fixture","k":1,"k":2}]' + tail + '}'), times=1)
        read(body)
    controlled(',"execution_stats":{"total_keys_examined":9007199254740993,"execution_time_ms":1.2300e-04}')
    check_stats({key: {"total_keys_examined": "9007199254740993", "execution_time_ms": "1.2300e-04"}.get(key, "Not reported")
                 for key in labels})
    expect(output.locator("pre")).to_contain_text('"k": 1')
    controlled("")
    expect(stats).to_contain_text("did not report")
    marker = "synthetic-unexpected-stat"
    for invalid in ["null", "[]", "{}", '{"results_returned":2}', '{"total_docs_examined":-1}',
                    '{"total_quorum_docs_examined":0.5}', '{"execution_time_ms":"7"}',
                    r'{"results_returned":1,"resul\u0074s_returned":0}',
                    '{"total_docs_examined":0,"extra":{"detail":"' + marker + '"}}']:
        controlled(',"execution_stats":' + invalid)
        expect(stats).to_contain_text("unreadable or unsupported")
        expect(stats.locator("dd")).to_have_count(0)
        expect(output.locator("li a")).to_have_text("fixture")
        assert marker not in page.content()
    controlled(r',"execution_stats":{},"execution_\u0073tats":{}')
    expect(status).to_contain_text("Could not read query results")
    expect(output).to_be_empty()
    before = list(requests)
    editor.fill(r'{"selector":{},"execution_stats":false,"execution_\u0073tats":true}')
    run.press("Enter")
    expect(status).to_contain_text("only one top-level execution_stats")
    assert requests == before
    # Edits and close each cancel a held read without publishing its reply.
    for close in [False, True]:
        editor.fill(body)
        intercept(held)
        run.click()
        page.wait_for_function("window.findReplyHeld")
        if close:
            panel.locator("summary").click()
        else:
            editor.fill("{}")
        route, actual = held.pop()
        route.fulfill(response=actual)
        if close:
            panel.locator("summary").click()
        expect(stats).to_have_count(0)
        expect(status).to_be_empty()
    # Same caller with a changed role set, then a real switch to an authorized caller.
    for change_name in [False, True]:
        open_panel(entry)
        editor.fill(body)
        intercept(held)
        run.press("Enter")
        page.wait_for_function("window.findReplyHeld")
        route, actual = held.pop()
        if change_name:
            login(page.request, base, "DOE_ADMIN")
        else:
            report = page.request.get(base + "/_session").json()
            report["userCtx"]["roles"] += ["changed-test-role"]
            page.route(base + "/_session", lambda r: r.fulfill(content_type="application/json", body=json.dumps(report)), times=1)
        route.fulfill(response=actual)
        expect(page.locator("#account-status")).to_contain_text("account changed" if change_name else "roles changed")
        expect(output).to_be_empty()
    # Native membership can change even when identity and session roles stay the same.
    login(page.request, base, "DOE_TEST")
    open_panel(entry)
    check_stats(read(body)["execution_stats"])
    expect(more).to_be_visible()
    assert setup.put(url + "/_security", data={"members": {"names": ["unassigned-fixture-name"]}}).ok
    with page.expect_response(endpoint) as denied:
        more.press("Enter")
    assert denied.value.status == 403
    expect(status).to_contain_text("HTTP 403")
    expect(more).to_be_hidden()
    expect(output).to_be_empty()
    assert all(method == "POST" and path in {url + "/_find", url + "/_partition/west/_find"} for method, path in requests)


if __name__ == "__main__":
    base = os.environ["DOE_TEST_URL"].rstrip("/")
    origin = urlsplit(base)
    if origin.scheme != "http" or origin.hostname not in ("127.0.0.1", "::1") or origin.username or origin.path:
        raise ValueError("Use a dedicated disposable loopback HTTP origin.")
    with sync_playwright() as runtime, ExitStack() as stack:
        exercise(runtime, base, stack)
    print("PASS native global and partition execution statistics, two indexes, exact page tokens, malformed reports and retirement")
