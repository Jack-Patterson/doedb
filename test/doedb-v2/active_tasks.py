"""Read-only active task snapshots on a dedicated, disposable loopback server."""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def exercise(runtime, base, stack):
    tasks = base + "/_active_tasks"
    entry = base + "/_utils/v2/"
    admin = os.environ["DOE_ADMIN_USER"], os.environ["DOE_ADMIN_PASSWORD"]
    member = os.environ["DOE_TEST_USER"], os.environ["DOE_TEST_PASSWORD"]

    def login(api, user):
        assert api.post(base + "/_session", data={"name": user[0], "password": user[1]}).ok
        assert api.get(base + "/_session").json()["userCtx"]["name"] == user[0]

    browser = runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"),
                                      ignore_default_args=["--disable-back-forward-cache"])
    stack.callback(browser.close)
    page = browser.new_page(viewport={"width": 1120, "height": 820})
    panel = page.locator("#active-tasks")
    toggle = panel.locator("summary")
    refresh = panel.get_by_role("button", name="Refresh tasks")
    results = panel.locator("#tasks-results")
    status = panel.get_by_role("status")
    reads = []
    page.on("request", lambda req: reads.append(req.method) if req.url == tasks else None)
    login(page.request, member)
    assert page.request.get(tasks).status == 401
    page.goto(entry)
    expect(page.locator("#identity")).to_contain_text(member[0])
    expect(panel).to_be_hidden()
    assert not reads

    login(page.request, admin)
    page.goto(entry)
    expect(toggle).to_be_visible()
    toggle.focus()
    toggle.press("Enter")
    assert not reads
    refresh.press("Enter")
    expect(status).to_contain_text("No active tasks reported by responding nodes")
    assert reads == ["GET"]

    db = "task-browser-" + uuid4().hex
    url = base + "/" + db
    assert page.request.put(url + "?q=1&n=1").status == 201
    fixture = runtime.request.new_context(max_redirects=0)
    stack.callback(fixture.dispose)
    login(fixture, admin)
    stack.callback(fixture.delete, url)
    assert fixture.post(url + "/_bulk_docs", data={"docs": [{"_id": str(i)} for i in range(1600)]}).ok
    design = {"views": {"sample": {"map": "function(d){for(var i=0;i<120;i++)emit([d._id,i],1);}"}}}
    assert fixture.put(url + "/_design/task-sample", data=design).ok
    cookie = "; ".join(c["name"] + "=" + c["value"] for c in fixture.storage_state()["cookies"])

    def build_index():
        req = Request(url + "/_design/task-sample/_view/sample?limit=1", headers={"Cookie": cookie})
        with urlopen(req, timeout=90) as response:
            assert response.status == 200

    with ThreadPoolExecutor(max_workers=1) as pool:
        building = pool.submit(build_index)
        while not building.done():
            if any(db in row.get("database", "") for row in fixture.get(tasks).json()):
                refresh.click()
                expect(results).to_contain_text("_design/task-sample")
                expect(results).to_contain_text(db)
                expect(results).to_contain_text("View indexing")
                break
            time.sleep(.04)
        else:
            raise AssertionError("The disposable index completed before the browser sampled it")
        building.result()

    marker = "private-fixture-marker"
    compactor = {"type": "database_compaction", "node": "couchdb@local.test", "database": "samples",
                 "phase": "docid_sort", "changes_done": 9007199254740993, "progress": 80}
    view = {"type": "view_compaction", "node": "couchdb@local.test", "database": "samples",
            "design_document": "_design/totals", "progress": 48}
    count_only = {"type": "replication", "node": "hidden@node.test", "source": marker,
                  "target": marker, "error": marker, "database": marker}
    other = dict(count_only, type="future_worker")
    sample = json.dumps([compactor, view, count_only, other])

    def reply(payload, media="application/json", code=200):
        page.route(tasks, lambda route: route.fulfill(status=code, content_type=media, body=payload), times=1)
        with page.expect_response(tasks):
            refresh.click()

    reply(sample)
    for value in ["9007199254740993", "Sorting document IDs", "80%", "Replication · 1", "Other tasks · 1"]:
        expect(results).to_contain_text(value)
    assert marker not in page.content() and "hidden@node.test" not in results.inner_text()
    assert not page.evaluate("x => [localStorage,sessionStorage].some(s => JSON.stringify(s).includes(x))", marker)
    assert not results.locator("a").count()
    shots = Path(os.environ["DOE_SCREENSHOTS"])
    shots.mkdir(parents=True, exist_ok=True)
    panel.screenshot(path=shots / "tasks-desktop.png")
    page.set_viewport_size({"width": 360, "height": 800})
    page.emulate_media(color_scheme="dark")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    panel.screenshot(path=shots / "tasks-mobile.png")

    invalid = ["{}", "[null]", "[{}]", '{"0":0}', '[{0:1}]',
               r'[{"type":"replication","t\u0079pe":"indexer","node":"a@b"}]',
               '[{"type":"replication","node":"a@b","opaque":{"x":1,"x":2}}]',
               json.dumps([other] * 201), json.dumps([dict(other, padding="a" * 262144)]),
               b'[{"type":"\xff"}]']
    for field, value in [("database", "https://example.test/"), ("node", "a@b/path"), ("phase", marker),
                         ("progress", 101), ("progress", -1), ("changes_done", 1.5), ("total_changes", "5")]:
        invalid.append(json.dumps([compactor, dict(compactor, **{field: value})]))
    invalid.append(json.dumps([dict(view, design_document="https://example.test")]))
    for payload, media in [(data, "application/json") for data in invalid] + [(sample, "text/html")]:
        reply(payload, media)
        expect(status).to_contain_text("Could not verify")
        expect(results).to_be_empty()
        assert marker not in page.content()
    for code in [401, 403, 503]:
        reply(marker, code=code)
        expect(status).to_contain_text(str(code) if code != 503 else "Could not verify")
        expect(results).to_be_empty()
        assert marker not in page.content()

    # Hold an authentic task reply across cancellation, panel closure and caller retirement.
    def hold():
        held = []
        page.evaluate("window.taskReplyHeld = false")
        def intercept(route):
            held.append((route, route.fetch(max_redirects=0)))
            page.evaluate("window.taskReplyHeld = true")
        page.route(tasks, intercept, times=1)
        refresh.click()
        expect(panel.locator("#tasks-cancel")).to_be_visible()
        page.wait_for_function("window.taskReplyHeld")
        assert held
        return held[0]

    route, actual = hold()
    panel.locator("#tasks-cancel").press("Enter")
    route.fulfill(response=actual)
    expect(status).to_have_text("Read canceled.")
    expect(refresh).to_be_focused()
    route, actual = hold()
    toggle.click()
    route.fulfill(response=actual)
    toggle.click()
    expect(status).to_be_empty()
    expect(results).to_be_empty()
    route, actual = hold()
    report = fixture.get(base + "/_session").json()
    report["userCtx"]["roles"] = []
    page.route(base + "/_session", lambda r: r.fulfill(content_type="application/json", body=json.dumps(report)), times=1)
    route.fulfill(response=actual)
    expect(page.locator("#account-status")).to_contain_text("roles changed")
    expect(results).to_be_empty()

    # Use a new cache-eligible page, without request interception.
    past = browser.new_page()
    login(past.request, admin)
    past.add_init_script("""addEventListener('pageshow', e => {
      if (e.persisted) sessionStorage.setItem('tasks-restored','yes');
    })""")
    past.goto(entry)
    past.locator("#active-tasks summary").click()
    past.locator("#tasks-refresh").click()
    expect(past.locator("#tasks-status")).to_contain_text("No active tasks")
    past.goto(base + "/_up")
    login(past.request, member)
    past.go_back(wait_until="commit")
    past.wait_for_function("sessionStorage.getItem('tasks-restored') === 'yes'")
    expect(past.locator("#tasks-results")).to_be_empty()
    expect(past.locator("#tasks-status")).to_be_empty()
    expect(past.locator("#active-tasks")).to_be_hidden()
    assert set(reads) == {"GET"}


if __name__ == "__main__":
    origin = os.environ["DOE_TEST_URL"].rstrip("/")
    parts = urlsplit(origin)
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "::1") or parts.username or parts.path:
        raise ValueError("Use a disposable loopback HTTP server.")
    with sync_playwright() as runtime, ExitStack() as stack:
        exercise(runtime, origin, stack)
    print("PASS native empty and live indexer, member denial, bounded redaction, roles, cancellation, BFCache and layout")
