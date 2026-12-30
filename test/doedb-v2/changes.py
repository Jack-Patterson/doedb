"""Exercise database-wide changes in the disposable standalone V2 fixture."""
import json
import os
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from fixtures import grant_document_reader

base = os.environ["DOE_TEST_URL"].rstrip("/")
member, admin = os.environ["DOE_TEST_USER"], os.environ["DOE_ADMIN_USER"]
db = "changes-" + uuid4().hex
api = base + "/" + db
entry = base + "/_utils/v2/?db=" + db
feed = api + "/_changes"
shots = Path(os.environ["DOE_SCREENSHOTS"])


def exercise(page, fixture):
    def login(name):
        key = "DOE_TEST_PASSWORD" if name == member else "DOE_ADMIN_PASSWORD"
        assert page.request.post(base + "/_session", data={"name": name, "password": os.environ[key]}).ok

    def permit(names):
        assert fixture.put(api + "/_security", data={"members": {"names": names}}).ok

    requests, mutations = [], []
    def observe(request):
        if request.url.startswith(feed):
            assert request.method == "GET"
            requests.append(parse_qs(urlsplit(request.url).query))
        if request.url.startswith(api + "/") and request.method in ["POST", "PUT", "DELETE"]:
            mutations.append(request.method)
    page.on("request", observe)
    panel = page.locator("#changes")
    summary = panel.locator(":scope > summary")
    start, more = page.locator("#changes-start"), page.locator("#changes-next")
    rows, status = page.locator("#changes-rows li"), page.locator("#changes-status")
    cursor = page.locator("#changes-cursor")

    def open_panel():
        page.goto(entry)
        expect(summary).to_be_visible()
        summary.focus()
        summary.press("Enter")
        expect(start).to_be_visible()

    def read(control):
        with page.expect_response(lambda r: r.url.startswith(feed + "?")) as event:
            control.click()
        return event.value

    permit([member])
    login(member)
    open_panel()
    assert not requests
    assert read(start).ok
    expect(status).to_contain_text("No change rows")
    ids = ["east:" + str(i) for i in range(19)] + ["east:<&/雪 +", "west:removed"]
    records = fixture.post(api + "/_bulk_docs", data={"docs": [{"_id": k} for k in ids]}).json()
    assert all(r.get("ok") for r in records)
    changed = fixture.put(api + "/" + quote(ids[0], safe=""), data={"_rev": records[0]["rev"], "v": 2}).json()
    deleted = fixture.delete(api + "/" + ids[-1] + "?rev=" + records[-1]["rev"]).json()
    first = read(start).json()
    expect(rows).to_have_count(20)
    assert first["pending"] == 1 and cursor.text_content() == first["last_seq"]
    assert requests[-1] == {"feed": ["normal"], "style": ["main_only"], "limit": ["20"], "since": ["0"]}
    assert parse_qs(urlsplit(rows.get_by_role("link", name=ids[-2], exact=True).get_attribute("href")).query)["doc"] == [ids[-2]]
    second = read(more).json()
    assert requests[-1]["since"] == [first["last_seq"]]
    expect(rows).to_have_count(1)
    expect(more).to_have_text("Check for newer changes")
    returned = {v["id"]: v for v in first["results"] + second["results"]}
    assert set(returned) == set(ids) and returned[ids[0]]["changes"] == [{"rev": changed["rev"]}]
    assert returned[ids[-1]]["deleted"] and returned[ids[-1]]["changes"] == [{"rev": deleted["rev"]}]
    expect(rows.first).to_contain_text(ids[-1])
    expect(rows.first).to_contain_text("Deleted · " + deleted["rev"])
    expect(rows.locator("a")).to_have_count(0)
    shots.mkdir(parents=True, exist_ok=True)
    page.set_viewport_size({"width": 1100, "height": 770})
    panel.screenshot(path=shots / "changes-desktop.png")
    page.set_viewport_size({"width": 360, "height": 740})
    page.emulate_media(color_scheme="dark")
    page.locator("#changes-checkpoint summary").click()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    panel.screenshot(path=shots / "changes-dark-360.png")
    assert read(more).json()["results"] == []
    expect(status).to_contain_text("No change rows")
    count = len(requests)
    page.goto(entry + "&partition=east")
    expect(page.locator("#partition-scope")).to_be_visible()
    expect(panel).to_be_hidden()
    assert len(requests) == count

    open_panel()
    # Wire spelling and query escaping survive the round trip, including integer
    # cursors beyond the exact JS Number range on compatible native endpoints.
    for token in [9007199254740993, "opaque+/&%# ?"]:
        payload = {"results": [], "last_seq": token, "pending": None}
        page.route(feed + "?*", lambda r: r.fulfill(json=payload), times=1)
        read(start)
        expect(cursor).to_have_text(str(token))
        expect(status).to_contain_text("Pending count unavailable")
        page.route(feed + "?*", lambda r: r.fulfill(json=payload), times=1)
        read(more)
        expect(status).to_contain_text("No change rows")
        assert requests[-1]["since"] == [str(token)]

    bad = json.dumps({"seq": "one", "id": "private-marker", "changes": [{"rev": "1-good"}]})
    for wire in [
        '{"results":[],"last_seq":"x","last_\\u0073eq":"y"}',
        '{"results":[' + bad.replace('"id":', '"id":"repeat","id":') + '],"last_seq":"x"}',
        '{"results":[' + bad.replace('"1-good"', 'false') + '],"last_seq":"x"}',
        '{"results":[' + ",".join([bad] * 21) + '],"last_seq":"x"}',
        '{"results":[],"last_seq":{"private-marker":1}}',
        '{"results":[],"last_seq":"x","pending":"private-marker"}',
        " " * (256 * 1024) + "{}",
    ]:
        page.route(feed + "?*", lambda r: r.fulfill(content_type="application/json", body=wire), times=1)
        read(start)
        expect(status).to_contain_text("Could not read")
        expect(panel).not_to_contain_text("private-marker")
        expect(rows).to_have_count(0)
        expect(more).to_be_hidden()
        assert cursor.text_content() == ""

    # Deliver the feed deadline while the independent final session check is
    # pending, then complete that check successfully.
    page.evaluate("""() => {
      const schedule = window.setTimeout;
      window.setTimeout = (fn, ms, ...args) => {
        if (ms === 12000) window.expireFeed = fn;
        return schedule(fn, ms, ...args);
      };
    }""")
    def expire_after_feed(route):
        def finish_session(check):
            report = check.fetch()
            try:
                assert report.ok and report.json()["userCtx"]["name"] == member
                page.evaluate("window.expireFeed()")
                check.fulfill(response=report)
            finally:
                report.dispose()
        page.route(base + "/_session", finish_session, times=1)
        route.continue_()
    page.route(feed + "?*", expire_after_feed, times=1)
    read(start)
    expect(status).to_contain_text("timed out")
    expect(rows).to_have_count(0)
    assert cursor.text_content() == "" and more.is_hidden()

    # Close with a real page held in transit. Reopening never releases that page.
    def close_during(route):
        res = route.fetch()
        assert res.ok
        summary.click()
        route.fulfill(response=res)
    page.route(feed + "?*", close_during, times=1)
    start.click()
    expect(start).to_be_hidden()
    summary.click()
    expect(rows).to_have_count(0)
    expect(more).to_be_hidden()
    read(start)
    expect(rows).to_have_count(20)
    page.goto(base + "/_utils/")
    page.go_back()
    expect(summary).to_be_visible()
    expect(rows).to_have_count(0)
    expect(start).to_be_hidden()

    open_panel()
    def swap(route):
        res = route.fetch()
        assert res.ok
        login(admin)
        route.fulfill(response=res)
    page.route(feed + "?*", swap, times=1)
    start.click()
    expect(page.locator("#account-status")).to_contain_text("workspace is closed")
    expect(rows).to_have_count(0)
    open_panel()
    assert read(start).ok
    expect(rows).to_have_count(20)

    login(member)
    open_panel()
    read(start)
    expect(rows).to_have_count(20)
    permit(["other-fixture-member"])
    assert read(more).status == 403
    expect(status).to_contain_text("denied")
    expect(rows).to_have_count(0)
    expect(more).to_be_hidden()
    grant = grant_document_reader(fixture, base, db, member)
    try:
        assert page.request.get(api + "/_all_docs?limit=1").ok
        assert page.request.get(feed + "?limit=1").status == 403
        open_panel()
        assert read(start).status == 403
        expect(status).to_contain_text("denied")
        expect(rows).to_have_count(0)
    finally:
        assert fixture.delete(grant, headers={"X-Couch-Persist": "false"}).ok
    # Use a separate native cookie account whose database membership is by role.
    name = "feed-member-" + uuid4().hex
    user_url = base + "/_users/org.couchdb.user:" + name
    password = uuid4().hex
    roles = ["feed-team", "feed-observer"]
    assert fixture.put(user_url, data={"name": name, "type": "user", "roles": roles, "password": password}).status == 201
    try:
        assert fixture.put(api + "/_security", data={"members": {"roles": [roles[0]]}}).ok
        assert page.request.post(base + "/_session", data={"name": name, "password": password}).ok
        open_panel()
        def reorder(check):
            res = check.fetch()
            try:
                data = res.json()
                original = data["userCtx"]["roles"]
                assert set(original) == set(roles)
                data["userCtx"]["roles"] = list(reversed(original)) + [original[0]]
                check.fulfill(response=res, json=data)
            finally:
                res.dispose()
        page.route(base + "/_session", reorder)
        assert read(start).ok
        expect(rows).to_have_count(20)
        page.unroute(base + "/_session", reorder)

        def revoke_while_held(route):
            res = route.fetch()
            try:
                assert res.ok and res.json()["results"]
                user = fixture.get(user_url).json()
                user["roles"] = [roles[1]]
                assert fixture.put(user_url, data=user).ok
                # Wait for native auth-cache invalidation on the same cookie.
                deadline = time.monotonic() + 5
                while True:
                    ctx = page.request.get(base + "/_session").json()["userCtx"]
                    assert ctx["name"] == name
                    if ctx["roles"] == [roles[1]]:
                        break
                    assert time.monotonic() < deadline, "Updated roles unavailable"
                    time.sleep(.025)
                route.fulfill(response=res)
            finally:
                res.dispose()
        page.route(feed + "?*", revoke_while_held, times=1)
        count = len(requests)
        more.click()
        expect(page.locator("#account-status")).to_contain_text("session roles changed")
        expect(rows).to_have_count(0)
        assert more.is_hidden() and cursor.text_content() == "" and len(requests) == count + 1
        assert page.request.get(feed + "?limit=1").status == 403
    finally:
        assert fixture.delete(user_url, params={"rev": fixture.get(user_url).json()["_rev"]}).ok
    assert not mutations


with sync_playwright() as pw:
    f = pw.request.new_context(http_credentials={"username": admin, "password": os.environ["DOE_ADMIN_PASSWORD"],
                                                "origin": base, "send": "always"})
    assert f.put(api + "?partitioned=true&q=1&n=1").status == 201
    try:
        with pw.chromium.launch(executable_path=os.environ.get("CHROMIUM")) as browser:
            exercise(browser.new_page(), f)
    finally:
        assert f.delete(api).ok
print("PASS native changes pages, exact cursors, tombstone, partition scope, member/admin, reader and revocation, lifecycle and zero UI writes")
