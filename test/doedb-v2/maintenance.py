"""Exercise scoped storage reports and user-confirmed native compaction on disposable data."""
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import quote, urlencode
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from fixtures import grant_document_reader

base = os.environ["DOE_TEST_URL"].rstrip("/")
admin, member = os.environ["DOE_ADMIN_USER"], os.environ["DOE_TEST_USER"]
db = "maintenance-" + uuid4().hex
root = base + "/" + db
entry = base + "/_utils/v2/?" + urlencode({"db": db})
name = "by/item +測#%"
ddoc = root + "/_design/" + quote(name, safe="")
evidence = Path(os.environ["DOE_SCREENSHOTS"])
evidence.mkdir(parents=True, exist_ok=True)


def signin(page, user):
    key = "DOE_ADMIN_PASSWORD" if user == admin else "DOE_TEST_PASSWORD"
    assert page.request.post(base + "/_session", data={"name": user, "password": os.environ[key]}).ok


def until(check):
    limit = time.monotonic() + 15
    while not check():
        assert time.monotonic() < limit, "native compaction state did not converge"
        time.sleep(.05)


def seed(f):
    assert f.put(root + "?q=1&n=1&partitioned=true").ok
    assert f.put(root + "/_security", data={"members": {"names": [member]}}).ok
    assert f.put(ddoc, data={"views": {"items": {"map": "function(d){if(d.label) emit(d.label,1)}"}}}).ok
    raw = '{"label":"exact","n":9223372036854775807,"items":[-9007199254740993,1.050]}'
    assert f.put(root + "/n:exact", data=raw, headers={"Content-Type": "application/json"}).ok
    docs = [{"_id": f"n:{i}", "label": str(i)} for i in range(80)]
    for j in range(8):
        for d in docs:
            d["label"] = str(j) + d["_id"] + ("x" * 160)
        res = f.post(root + "/_bulk_docs", data={"docs": docs}).json()
        assert all(r["ok"] for r in res)
        for d, r in zip(docs, res):
            d["_rev"] = r["rev"]
        assert f.get(root + "/_partition/n/_design/" + quote(name, safe="") + "/_view/items").ok
    return f.get(root + "/n:exact").text()


def exercise(browser, f, before):
    page = browser.new_page(viewport={"width": 1150, "height": 840})
    sent, tasks = [], []
    def track(r):
        if "/_compact" in r.url and r.method == "POST": sent.append(r.url)
        if "_active_tasks" in r.url or "/_node/" in r.url: tasks.append(r.url)
    page.on("request", track)
    get = lambda suffix: page.locator("#maint-" + suffix)
    status = get("status")
    toggle = page.locator("#maintenance > summary")

    def enter():
        page.goto(entry)
        toggle.click()

    def refresh():
        get("read").click()
        expect(get("facts")).to_contain_text("bytes")

    def review():
        refresh()
        get("review").click()
        expect(get("cancel")).to_be_focused()

    def submit():
        with page.expect_response(lambda r: r.request.method == "POST" and "/_compact" in r.url) as ack:
            get("send").click()
        return ack.value.status

    signin(page, member)
    enter()
    review()
    expect(get("design")).to_be_hidden()
    assert submit() == 401
    expect(status).to_contain_text("Server rejected compaction. HTTP 401")
    assert not f.get(root).json()["compact_running"]

    # The user has reviewed as a member. Switch silently to a valid admin;
    # the central caller preflight retires the old confirmation before POST.
    review()
    count = len(sent)
    signin(page, admin)
    get("send").click()
    expect(page.locator("#account-status")).to_contain_text("account changed")
    assert len(sent) == count

    enter()
    native = f.get(root).json()
    start = native.pop("instance_start_time")
    assert isinstance(start, str) and re.fullmatch(r"[1-9][0-9]{9}", start)
    def report_with(members):
        # Construct raw members so duplicates and their original types survive.
        body = json.dumps(native)[:-1] + members + "}"
        page.route(root, lambda route: route.fulfill(content_type="application/json", body=body), times=1)

    timestamp = ',"instance_start_time":'
    for fields in ["", timestamp + "false", timestamp + start, timestamp + '""',
                   timestamp + '"1e9"', (timestamp + json.dumps(start)) * 2]:
        report_with(fields)
        get("read").click()
        expect(status).to_contain_text("Could not verify")
        expect(get("facts")).to_be_empty()
        expect(get("review")).to_be_hidden()
    report_with(timestamp + json.dumps(start) + ',0:"fixture-note"')
    get("read").click()
    expect(status).to_contain_text("Could not verify")
    expect(get("facts")).to_be_empty()
    expect(get("review")).to_be_hidden()
    assert "fixture-note" not in status.inner_text()
    report_with(timestamp + '"0"')
    refresh()
    expect(status).to_contain_text("No database timestamp")
    expect(get("review")).to_be_hidden()
    # The review can start with genuine metadata and lose its timestamp,
    # or observe another valid shard timestamp, during the final recheck.
    for fields, message in [("", "Could not verify"), (timestamp + '"0"', "Target status changed"),
                            (timestamp + json.dumps(str(int(start) + 1)), "Target status changed")]:
        review()
        report_with(fields)
        get("send").click()
        expect(status).to_contain_text(message)
        expect(get("review")).to_be_hidden()
    assert len(sent) == count
    review()
    expect(get("warning")).to_contain_text(db)
    get("cancel").click()
    expect(get("review")).to_be_focused()
    assert len(sent) == count
    get("review").press("Enter")
    page.screenshot(path=str(evidence / "maintenance-desktop.png"))
    assert submit() == 202
    expect(status).to_contain_text("Request accepted")
    # Independent native observation on the single disposable physical shard.
    local = base + "/_node/_local/"
    descriptor = f.get(local + "_dbs/" + db).json()
    suffix = descriptor["shard_suffix"]
    if isinstance(suffix, list): suffix = bytes(suffix).decode("ascii")
    shard = local + quote("shards/00000000-ffffffff/" + db + suffix, safe="")
    until(lambda: f.get(shard).json().get("compacted_seq", 0) > 0 and not f.get(root).json()["compact_running"])
    refresh()
    expect(get("facts")).to_contain_text("Idle")
    expect(status).to_contain_text("cannot establish")
    get("dismiss").click()
    assert f.get(root + "/n:exact").text() == before

    # A DB admin as reported by native security can compact its named design.
    assert f.put(root + "/_security", data={"admins":{"names":[member]}, "members":{"names":[member]}}).ok
    signin(page, member)
    enter()
    get("scope").select_option("design")
    get("design").fill("missing")
    get("read").click()
    expect(status).to_contain_text("HTTP 404")
    expect(get("review")).to_be_hidden()
    get("design").fill(name)
    report = ddoc + "/_info"
    initial = f.get(report).json()["view_index"]["sizes"]["file"]
    rows = root + "/_partition/n/_design/" + quote(name, safe="") + "/_view/items"
    indexed = f.get(rows).json()["rows"]
    review()
    count = len(sent)
    def changed_signature(route):
        body = route.fetch(max_redirects=0).json()
        body["view_index"]["signature"] = "synthetic-replacement"
        route.fulfill(json=body)
    page.route(report, changed_signature)
    get("send").click()
    expect(status).to_contain_text("Target status changed")
    assert len(sent) == count
    page.unroute(report)
    review()
    assert submit() == 202
    expect(status).to_contain_text("Request accepted")
    def settled():
        info = f.get(report).json()["view_index"]
        return not info["compact_running"] and info["sizes"]["file"] < initial
    until(settled)
    print("Native design file bytes", initial, "→", f.get(report).json()["view_index"]["sizes"]["file"])
    assert f.get(rows).json()["rows"] == indexed and f.get(root + "/n:exact").text() == before
    refresh()
    get("dismiss").click()

    # Substitute a lost acknowledgement after the real native request.
    compact = root + "/_compact/" + quote(name, safe="")
    def unknown(route):
        assert route.fetch(max_redirects=0).status == 202
        route.fulfill(status=502, json={"error":"synthetic uncertainty"})
    page.route(compact, unknown)
    review()
    count = len(sent)
    assert submit() == 502
    expect(status).to_contain_text("may have reached the server")
    expect(get("review")).to_be_hidden()
    enter()
    expect(get("design")).to_have_value(name)
    expect(status).to_contain_text("may have reached the server")
    expect(get("dismiss")).to_be_hidden()
    refresh()
    get("dismiss").click()
    assert len(sent) == count + 1
    page.unroute(compact)

    # Replace only the acknowledgement after a real design compaction POST.
    # Ambiguous replies must retain the original receipt across reload.
    for body in ['{"ok":false,"ok":true}', '{"ok":"true"}', '{"ok":true,"other":1}', '{"ok":']:
        until(lambda: not f.get(report).json()["view_index"]["compact_running"])
        def malformed(route):
            assert route.fetch(max_redirects=0).status == 202
            route.fulfill(status=202, content_type="application/json", body=body)
        page.route(compact, malformed, times=1)
        review()
        count = len(sent)
        assert submit() == 202
        expect(status).to_contain_text("HTTP 202 did not confirm acceptance")
        enter()
        expect(status).to_contain_text("may have reached the server")
        expect(get("review")).to_be_hidden()
        expect(get("dismiss")).to_be_hidden()
        refresh()
        get("dismiss").click()
        assert len(sent) == count + 1

    # Native commit succeeds, but the browser receives the acknowledgement
    # after another caller has replaced its cookie without broadcasting.
    until(lambda: not f.get(report).json()["view_index"]["compact_running"])
    review()
    held = []
    def hold(route):
        answer = route.fetch(max_redirects=0)
        assert answer.status == 202
        held.append((route, answer))
    page.route(compact, hold)
    get("send").click()
    deadline = time.monotonic() + 8
    while not held:
        assert time.monotonic() < deadline
        page.wait_for_timeout(15)
    signin(page, admin)
    held[0][0].fulfill(response=held[0][1])
    expect(page.locator("#account-status")).to_contain_text("account changed")
    expect(get("facts")).to_be_empty()
    enter()
    expect(status).to_be_empty()
    page.unroute(compact)
    signin(page, member)
    enter()
    expect(status).to_contain_text("may have reached the server")
    refresh()
    get("dismiss").click()
    assert f.get(root + "/n:exact").text() == before
    page.goto(entry + "&partition=n")
    expect(page.locator("#partition-scope")).to_be_visible()
    expect(page.locator("#maintenance")).to_be_hidden()
    assert tasks == []
    page.close()


def reader_and_history(browser, f):
    assert f.put(root + "/_security", data={"members":{"names":["other-fixture"]}}).ok
    with_grant = grant_document_reader(f, base, db, member)
    page = browser.new_page(viewport={"width":360,"height":760}, color_scheme="dark")
    try:
        signin(page, admin)
        page.add_init_script("""if (location.search) addEventListener('pageshow', e => {
            if (e.persisted) sessionStorage.setItem('maintenance-restored', 'yes');
        })""")
        page.goto(entry)
        panel = page.locator("#maintenance")
        panel.locator("summary").click()
        page.locator("#maint-read").click()
        expect(page.locator("#maint-facts")).to_contain_text("bytes")
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        panel.evaluate("p => p.scrollIntoView({block:'start'})")
        page.screenshot(path=str(evidence / "maintenance-mobile-dark.png"))
        page.evaluate("""() => addEventListener('pagehide', () => {
          const panel = document.querySelector('#maintenance');
          sessionStorage.setItem('maintenance-cleared', JSON.stringify(
            [panel.open, document.querySelector('#maint-facts').textContent]));
        }, {once:true})""")
        page.goto(base + "/_utils/v2/")
        assert page.evaluate("JSON.parse(sessionStorage.getItem('maintenance-cleared'))") == [False, ""]
        signin(page, member)
        page.evaluate("history.back()")
        expect(page).to_have_url(entry)
        expect(panel.locator("summary")).to_be_visible()
        expect(page.locator("#maint-facts")).to_be_empty()
        restored = page.evaluate("sessionStorage.getItem('maintenance-restored') === 'yes'")
        print("Maintenance history returned under reader, pageshow.persisted", restored)
        assert restored
        page.reload()
        panel.locator("summary").click()
        page.locator("#maint-read").click()
        expect(page.locator("#maint-status")).to_contain_text("HTTP 403")
        expect(page.locator("#maint-review")).to_be_hidden()
        assert page.request.post(root + "/_compact", data={}).status in (401,403)
        assert page.request.get(root + "/n:exact").ok
    finally:
        page.close()
        f.delete(with_grant, headers={"X-Couch-Persist":"false"})


with sync_playwright() as runtime:
    f = runtime.request.new_context(http_credentials={"username":admin,"password":os.environ["DOE_ADMIN_PASSWORD"],
                                                     "origin":base,"send":"always"})
    try:
        original = seed(f)
        assert "9223372036854775807" in original and "-9007199254740993" in original
        with runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"),
                                     ignore_default_args=["--disable-back-forward-cache"]) as browser:
            exercise(browser, f, original)
            reader_and_history(browser, f)
    finally:
        f.delete(root)
        f.dispose()
print("PASS native database and design compaction, receipts, callers, read access and scoped storage")
