"""Individual scheduler snapshots on a dedicated, disposable loopback listener."""
import json
import os
import time
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def session(api, base, profile):
    name = os.environ[profile + "_USER"]
    assert api.post(base + "/_session", data={"name": name, "password": os.environ[profile + "_PASSWORD"]}).ok
    assert api.get(base + "/_session").json()["userCtx"]["name"] == name


def exercise(runtime, base, stack):
    admin = runtime.request.new_context(max_redirects=0)
    stack.callback(admin.dispose)
    session(admin, base, "DOE_ADMIN")
    browser = runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"),
                                      ignore_default_args=["--disable-back-forward-cache"])
    stack.callback(browser.close)
    page = browser.new_page(viewport={"width": 1120, "height": 840})
    page.add_init_script("addEventListener('pageshow',e=>{if(e.persisted)sessionStorage.setItem('jobs-bfcache','yes')})")
    endpoint = base + "/_scheduler/jobs?limit=5&skip="
    entry = base + "/_utils/v2/"
    panel = page.locator("#replication-jobs")
    button = panel.locator("#jobs-refresh")
    status = panel.locator("#jobs-status")
    cards = panel.locator("article")
    observed = []
    def observe(request):
        if urlsplit(request.url).path.startswith(("/_scheduler", "/_replicat", "/_node/")):
            observed.append((request.method, request.url))
    page.on("request", observe)
    session(page.request, base, "DOE_TEST")
    for path in ("jobs", "docs"):
        assert page.request.get(base + "/_scheduler/" + path + "?limit=5").status == 401
    page.goto(entry)
    expect(page.locator("#identity")).to_contain_text(os.environ["DOE_TEST_USER"])
    expect(panel).to_be_hidden()
    assert observed == []

    session(page.request, base, "DOE_ADMIN")
    page.goto(entry)
    toggle = panel.locator("summary")
    toggle.press("Enter")
    assert not observed
    button.press("Enter")
    expect(status).to_contain_text("No jobs reported")
    expect(cards).to_have_count(0)
    prefix = "monitor-" + uuid4().hex
    def database(suffix):
        url = base + "/" + prefix + suffix
        assert admin.put(url + "?q=1&n=1").status == 201
        stack.callback(admin.delete, url)
        return url
    def remove_job(url):
        response = admin.head(url)
        if response.status != 404:
            assert response.ok and admin.delete(url, params={"rev": json.loads(response.headers["etag"])}).ok
    def local_url(url):
        return {"url": url, "auth": {"basic": {"username": os.environ["DOE_ADMIN_USER"],
                                                "password": os.environ["DOE_ADMIN_PASSWORD"]}}}
    source = database("-source")
    assert admin.put(source + "/sample", data={"sample": True}).ok
    targets = [database("-target-" + str(i)) for i in range(6)]
    for i, target in enumerate(targets):
        url = base + "/_replicator/" + prefix + str(i)
        assert admin.put(url, data={"source": local_url(source), "target": local_url(target),
                                    "continuous": True, "checkpoint_interval": 1000}).status == 201
        stack.callback(remove_job, url)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        rows = admin.get(base + "/_scheduler/jobs?limit=6").json()["jobs"]
        if len(rows) == 6 and all((r["info"] or {}).get("docs_written") == 1 for r in rows):
            break
        time.sleep(.3)
    assert len(rows) == 6 and all((r["info"] or {}).get("docs_written") == 1 for r in rows)
    assert all(admin.get(t + "/sample").ok for t in targets)
    button.click()
    expect(status).to_contain_text("jobs 1–5 of 6")
    expect(cards).to_have_count(5)
    for i, row in enumerate(rows[:5]):
        card = cards.nth(i)
        assert row["pid"] and row["history"][0]["type"] == "started"
        expect(card.locator("h3")).to_have_text(f"Job {i+1} · Running")
        assert card.locator("dd").all_text_contents() == [row["start_time"], row["history"][0]["timestamp"],
            *[str(row["info"][k]) for k in ("docs_read", "docs_written", "doc_write_failures")]]
        rendered = panel.inner_text()
        for key in ("id", "source", "target", "node", "doc_id", "user"):
            value = row[key]
            if value is not None:
                assert isinstance(value, str) and value not in rendered
    shots = Path(os.environ["DOE_SCREENSHOTS"])
    shots.mkdir(parents=True, exist_ok=True)
    panel.screenshot(path=shots / "jobs-desktop.png")
    panel.locator("#jobs-next").press("Enter")
    expect(cards).to_have_count(1)
    expect(cards.locator("h3")).to_have_text("Job 6 · Running")
    expect(button).to_be_focused()
    button.click()
    expect(status).to_contain_text("jobs 6–6 of 6")
    page.set_viewport_size({"width": 360, "height": 800})
    page.emulate_media(color_scheme="dark")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    panel.screenshot(path=shots / "jobs-dark-360.png")
    panel.locator("#jobs-prev").click()
    expect(cards).to_have_count(5)
    assert observed == [("GET", endpoint + str(n)) for n in [0, 0, 5, 5, 0]]

    marker = "synthetic-private-field-" + uuid4().hex
    sample = {"id": marker, "pid": None, "node": marker, "source": marker, "target": marker, "user": marker,
              "doc_id": marker, "auth": {"password": marker}, "debug": marker, "start_time": "2024-02-29T01:02:03Z",
              "history": [{"type": marker, "timestamp": "2024-03-01T11:10:00Z", "reason":marker}],
              "info": {"docs_read": 9007199254740993, "source_seq": marker, "error": marker}}
    def mock(wire):
        page.route(endpoint + "0", lambda r: r.fulfill(content_type="application/json", body=wire), times=1)
        button.click()
    def snapshot(row):
        return json.dumps({"offset": 0, "total_rows": 1, "jobs": [row]})

    mock(snapshot(sample))
    expect(cards.locator("h3")).to_have_text("Job 1 · Unknown")
    expect(cards.locator("dd").nth(2)).to_have_text("9007199254740993")
    expect(cards.locator("dd").last).to_have_text("Unreported")
    for kind, label in [("added", "Pending"), ("stopped", "Pending"), ("crashed", "Crashed")]:
        sample["history"][0]["type"] = kind
        mock(snapshot(sample))
        expect(cards.locator("h3")).to_have_text("Job 1 · " + label)
    for wire in (snapshot({**sample, "info": {"docs_read": -1}}), snapshot({**sample, "info": {"docs_written": "1"}}),
                 snapshot({**sample, "start_time": "2024-02-31T00:00:00Z"}), snapshot({**sample, "history": {}}),
                 snapshot(sample).replace('"total_rows": 1', '"total_rows": 2'),
                 snapshot(sample).replace('"docs_read":', '"docs_read":1,"docs_read":'),
                 snapshot(sample).replace('"jobs":', '"j\\u006fbs":[],"jobs":'), " " * (256 * 1024) + snapshot(sample)):
        mock(wire)
        expect(status).to_contain_text("Could not verify")
        expect(cards).to_have_count(0)
    assert marker not in page.content()
    assert not page.evaluate("s=>[localStorage,sessionStorage].some(x=>JSON.stringify(x).includes(s))", marker)

    for action in ("cancel", "close", "role", "account"):
        held = []
        page.route(endpoint + "0", lambda route: held.append(route), times=1)
        with page.expect_request(endpoint + "0"):
            button.click()
        # The request event can precede Playwright delivering its routing callback.
        deadline = time.monotonic() + 5
        while not held and time.monotonic() < deadline:
            page.wait_for_timeout(10)
        assert len(held) == 1
        route = held.pop()
        response = route.fetch(max_redirects=0)
        assert response.status == 200
        if action == "cancel":
            panel.locator("#jobs-cancel").click()
        elif action == "close":
            toggle.click()
        elif action == "role":
            report = admin.get(base + "/_session").json()
            report["userCtx"]["roles"] = []
            page.route(base + "/_session", lambda r: r.fulfill(json=report), times=1)
        else:
            session(page.request, base, "DOE_TEST")
        route.fulfill(response=response)
        expect(cards).to_have_count(0)
        if action in ("role", "account"):
            expect(page.locator("#account-status")).to_contain_text("previous workspace is closed")
            expect(status).to_be_empty()
            if action == "role":
                page.goto(entry)
                toggle.click()
        elif action == "close":
            toggle.click()
            expect(status).to_be_empty()
        else:
            expect(status).to_have_text("Read canceled.")

    session(page.request, base, "DOE_ADMIN")
    page.goto(entry)
    toggle.click()
    button.click()
    expect(cards).to_have_count(5)
    page.goto(base + "/_up")
    session(page.request, base, "DOE_TEST")
    page.go_back(wait_until="commit")
    page.wait_for_function("sessionStorage.getItem('jobs-bfcache') === 'yes'")
    expect(cards).to_have_count(0)
    expect(status).to_be_empty()
    assert all(m == "GET" and u in (endpoint + "0", endpoint + "5") for m,u in observed)


if __name__ == "__main__":
    base = os.environ["DOE_TEST_URL"].rstrip("/")
    origin = urlsplit(base)
    if origin.scheme != "http" or origin.hostname not in ("127.0.0.1", "::1") or origin.username or origin.path:
        raise ValueError("Use a dedicated disposable loopback HTTP server.")
    with sync_playwright() as runtime, ExitStack() as stack:
        exercise(runtime, base, stack)
    print("PASS six native scheduled jobs, positive counters, real 5+1 paging, native denial, private fields suppressed and reads retired")
