"""Replication status on a dedicated, disposable loopback server with an empty scheduler."""
import json
import os
import re
import secrets
import time
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from fixtures import grant_document_reader


def exercise(runtime, base, stack):
    def api():
        ctx = runtime.request.new_context(max_redirects=0)
        stack.callback(ctx.dispose)
        return ctx

    def session(ctx, user):
        assert ctx.post(base + "/_session", data={"name": user[0], "password": user[1]}).ok
        assert ctx.get(base + "/_session").json()["userCtx"]["name"] == user[0]

    admin_user = os.environ["DOE_ADMIN_USER"], os.environ["DOE_ADMIN_PASSWORD"]
    admin = api()
    session(admin, admin_user)
    jobs = base + "/_scheduler/jobs?limit=0"
    gauges = base + "/_node/_local/_stats/couch_replicator/jobs"
    missing = admin.get(gauges + "/absent-fixture-gauge")
    assert missing.status == 200 and missing.text().strip() == "null"
    initial = admin.get(jobs).json()
    if initial != {"total_rows": 0, "offset": 0, "jobs": []}:
        raise RuntimeError("This regression requires an empty disposable scheduler.")
    repdb = base + "/_replicator"
    original = admin.get(repdb + "/_security")
    assert original.ok
    ident = uuid4().hex
    users = [("obs-" + ident + suffix, secrets.token_urlsafe(24)) for suffix in ("a", "b", "reader")]

    def remove_doc(url):
        head = admin.head(url)
        if head.status != 404:
            assert head.ok and admin.delete(url, params={"rev": json.loads(head.headers["etag"])}).ok

    callers = []
    for name, password in users:
        url = base + "/_users/org.couchdb.user:" + name
        assert admin.put(url, data={"type": "user", "name": name, "roles": [], "password": password}).status == 201
        stack.callback(remove_doc, url)
        caller = api()
        session(caller, (name, password))
        callers.append(caller)
    names = [u[0] for u in users[:2]]
    dbs = []
    for suffix in ["source", "target"]:
        db = "obs-" + ident + "-" + suffix
        url = base + "/" + db
        assert admin.put(url + "?q=1&n=1").status == 201
        stack.callback(admin.delete, url)
        assert admin.put(url + "/_security", data={"members": {"names": names}}).ok
        dbs.append(db)
    grant = grant_document_reader(admin, base, dbs[0], users[2][0])
    stack.callback(admin.delete, grant, headers={"X-Couch-Persist": "false"})
    assert admin.put(base + "/" + dbs[0] + "/witness", data={"sample": True}).ok
    assert callers[2].get(base + "/" + dbs[0] + "/witness").ok
    stack.callback(admin.put, repdb + "/_security", data=original.json())
    assert admin.put(repdb + "/_security", data={"members": {"names": names}}).ok

    browser = runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"),
                                      ignore_default_args=["--disable-back-forward-cache"])
    stack.callback(browser.close)
    page = browser.new_page(viewport={"width": 1120, "height": 840})
    requests = []
    def observe(request):
        path = urlsplit(request.url).path
        if path.startswith(("/_scheduler", "/_replicator", "/_replicate", "/_node/")):
            requests.append((request.method, request.url))
    page.on("request", observe)
    entry = base + "/_utils/v2/"
    session(page.request, admin_user)
    page.goto(entry)
    panel = page.locator("#replication-status")
    toggle = panel.locator("summary")
    toggle.press("Enter")
    button = panel.get_by_role("button", name="Refresh status")
    count = panel.locator("#replication-scheduled")
    assert requests == []
    button.press("Enter")
    expect(count).to_have_text("0")

    for i, (name, password) in enumerate(users[:2]):
        def endpoint(db):
            return {"url": base + "/" + db, "auth": {"basic": {"username": name, "password": password}}}
        url = repdb + "/obs-" + ident + str(i)
        assert callers[i].put(url, data={"source": endpoint(dbs[i]), "target": endpoint(dbs[1-i]),
                                         "continuous": True}).status == 201
        stack.callback(remove_doc, url)
    # Wait for native scheduling without reading either owner's row or credentials.
    deadline = time.monotonic() + 60
    while admin.get(jobs).json()["total_rows"] != 2:
        if time.monotonic() >= deadline:
            raise AssertionError("Two disposable jobs did not reach the scheduler.")
        time.sleep(0.3)
    while admin.get(gauges).json()["running"]["value"] != 2:
        if time.monotonic() >= deadline:
            raise AssertionError("The local gauge did not report both running jobs.")
        time.sleep(0.3)
    button.click()
    expect(count).to_have_text("2")
    expect(panel.locator("#replication-running")).to_have_text("2")
    for state in ["running", "pending", "crashed"]:
        expect(panel.locator("#replication-" + state)).to_have_text(re.compile(r"^\d+$"))
    assert set(requests) == {("GET", jobs), ("GET", gauges)}
    shots = Path(os.environ["DOE_SCREENSHOTS"])
    shots.mkdir(parents=True, exist_ok=True)
    panel.screenshot(path=shots / "replication-desktop.png")
    page.set_viewport_size({"width": 360, "height": 800})
    page.emulate_media(color_scheme="dark")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    panel.screenshot(path=shots / "replication-mobile.png")

    marker = "synthetic-private-endpoint-marker"
    def body(route, data):
        route.fulfill(content_type="application/json", body=json.dumps(data))
    page.route(jobs, lambda r: body(r, {"total_rows": 9007199254740993, "offset": 0, "jobs": []}), times=1)
    page.route(gauges, lambda r: r.fulfill(status=404, body=marker), times=1)
    button.press("Enter")
    expect(count).to_have_text("9007199254740993")
    expect(panel.locator("#replication-running")).to_have_text("Unknown")
    # Native stats uses JSON null for an absent path. Keep the independent total.
    page.route(gauges, lambda r: r.fulfill(content_type="application/json", body=missing.text()), times=1)
    button.click()
    expect(count).to_have_text("2")
    for state in ["running", "pending", "crashed"]:
        expect(panel.locator("#replication-" + state)).to_have_text("Unknown")

    page.route(gauges, lambda r: body(r, {"running": {"type": "gauge", "value": 1}}), times=1)
    button.click()
    expect(panel.locator("#replication-running")).to_have_text("1")
    expect(panel.locator("#replication-pending")).to_have_text("Unknown")
    for url, payload in [(jobs, "null"), (jobs, '{"offset":0,"jobs":[],"total_rows":0,"total_rows":2}'),
                         (jobs, '{"offset":0,"jobs":[],"total_rows":"2"}'), (gauges, '"null"'),
                         (jobs, '{0:1,"offset":0,"jobs":[],"total_rows":2}'),
                         (gauges, '{"running":{0:1,"type":"gauge","value":2}}'),
                         (gauges, '[]'), (gauges, '{"pending":false}'),
                         (gauges, '{"running":{"type":"gauge","value":0,"value":2}}')]:
        page.route(url, lambda r: r.fulfill(content_type="application/json", body=payload), times=1)
        with page.expect_response(url):
            button.click()
        expect(button).to_have_attribute("aria-disabled", "false")
        expect(panel.locator("#replication-message")).to_contain_text("Could not verify")
        expect(count).to_be_empty()
    page.route(jobs, lambda r: body(r, {"total_rows": 1, "offset": 0, "jobs": [{"source": marker}]}), times=1)
    button.click()
    expect(panel.locator("#replication-message")).to_contain_text("Could not verify")
    expect(count).to_be_empty()
    assert marker not in page.content()
    assert not page.evaluate("s => [localStorage,sessionStorage].some(t => JSON.stringify(t).includes(s))", marker)

    page.route(gauges, lambda r: body(r, {"padding": marker * 12000}), times=1)
    with page.expect_response(gauges):
        button.click()
    expect(panel.locator("#replication-message")).to_contain_text("Could not verify")
    expect(count).to_be_empty()

    # Same caller loses the advertised administrator role during a read.
    def revoke(route):
        actual = route.fetch(max_redirects=0)
        report = admin.get(base + "/_session").json()
        report["userCtx"]["roles"] = []
        page.route(base + "/_session", lambda r: body(r, report), times=1)
        route.fulfill(response=actual)
    page.route(jobs, revoke, times=1)
    button.click()
    expect(panel.locator("#replication-message")).to_contain_text("Could not verify")
    expect(count).to_be_empty()
    button.click()
    expect(count).to_have_text("2")
    # Suspend while a successful native response is held.
    held = []
    page.route(gauges, lambda r: held.append((r, r.fetch(max_redirects=0))), times=1)
    with page.expect_request(gauges):
        button.click()
    toggle.press("Enter")
    expect(count).to_be_empty()
    assert held
    route, reply = held.pop()
    route.fulfill(response=reply)
    toggle.press("Enter")
    expect(panel.locator("#replication-counts")).to_be_hidden()
    def change_caller(route):
        actual = route.fetch(max_redirects=0)
        session(page.request, users[0])
        route.fulfill(response=actual)
    page.route(jobs, change_caller, times=1)
    button.click()
    expect(page.locator("#account-status")).to_contain_text("account changed")
    expect(count).to_be_empty()
    # Restore a previously populated page after the same-origin cookie changed.
    history_page = browser.new_page()
    history_page.add_init_script("""addEventListener('pageshow', e => {
      if (e.persisted) sessionStorage.setItem('replication-restored', 'yes');
    })""")
    session(history_page.request, admin_user)
    history_page.goto(entry)
    history_page.locator("#replication-status summary").click()
    history_page.locator("#replication-refresh").click()
    expect(history_page.locator("#replication-scheduled")).to_have_text("2")
    history_page.goto(base + "/_up")
    session(history_page.request, users[2])
    history_page.go_back(wait_until="commit")
    expect(history_page.locator("#replication-counts")).to_be_hidden()
    expect(history_page.locator("#replication-scheduled")).to_be_empty()
    history_page.wait_for_function("sessionStorage.getItem('replication-restored') === 'yes'", timeout=5000)
    history_page.close()
    for caller, user in zip(callers, users):
        for endpoint_url in [jobs, base + "/_scheduler/docs?limit=0", gauges]:
            assert caller.get(endpoint_url).status == 401
        session(page.request, user)
        requests.clear()
        page.goto(entry)
        expect(page.locator("#identity")).to_contain_text(user[0])
        expect(panel).to_be_hidden()
        assert not requests


if __name__ == "__main__":
    base = os.environ["DOE_TEST_URL"].rstrip("/")
    origin = urlsplit(base)
    if origin.scheme != "http" or origin.hostname not in ("127.0.0.1", "::1") or origin.username or origin.path:
        raise ValueError("Use a dedicated disposable loopback HTTP origin.")
    with sync_playwright() as runtime, ExitStack() as stack:
        exercise(runtime, base, stack)
    print("PASS replication counts, two owners, native denials, stale callbacks and responsive layout")
