"""Inspect native database permissions on a disposable release."""
import json
import os
import secrets
import time
from pathlib import Path
from urllib.parse import quote, urlencode
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

base = os.environ["DOE_TEST_URL"].rstrip("/")
admin, member = os.environ["DOE_ADMIN_USER"], os.environ["DOE_TEST_USER"]
curator = "curator-" + uuid4().hex
password = secrets.token_urlsafe(24)
suffix = "field+notes-" + uuid4().hex
database = "permissions/" + suffix
url = base + "/" + quote(database, safe="")
security = url + "/_security"
workspace = base + "/_utils/v2/?" + urlencode({"db": database})
evidence = Path(os.environ["DOE_SCREENSHOTS"])
evidence.mkdir(parents=True, exist_ok=True)
config = {"admins": {"roles": ["local-curator"], "custom": {"stamp": -9223372036854775808}},
          "members": {"names": [member]}, "custom": {"stamp": 9223372036854775807, "label": "<native>"}}


def login(page, account, secret):
    assert page.request.post(base + "/_session", data={"name": account, "password": secret}).ok


def exercise(browser, fixture):
    page = browser.new_page(viewport={"width": 1120, "height": 780})
    panel = page.locator("#security")
    status = panel.locator("#security-status")
    raw = panel.locator("#security-object")
    writes = []
    page.on("request", lambda r: writes.append((r.method, r.url)) if r.method not in ("GET", "HEAD") else None)

    def read():
        with page.expect_response(lambda r: r.url == security and r.request.method == "GET"):
            panel.locator("#security-read").click()

    def check_raw(wire):
        expect(raw).to_have_text(wire, use_inner_text=False)
        assert raw.text_content() == wire

    def open_panel(target=workspace):
        page.goto(target)
        toggle = panel.locator(":scope > summary")
        expect(toggle).to_be_visible()
        toggle.focus()
        expect(toggle).to_be_focused()
        toggle.press("Enter")
        expect(panel).to_have_js_property("open", True)

    login(page, member, os.environ["DOE_TEST_PASSWORD"])
    open_panel()
    read()
    expect(status).to_contain_text("Read only")
    expect(panel.locator("#security-summary")).to_contain_text("Administrator roles")
    panel.locator("#security-raw summary").press("Enter")
    check_raw(fixture.get(security).text())
    expect(panel.get_by_role("button")).to_have_count(1)
    expect(status).to_contain_text("snapshot")
    summary = panel.locator("#security-summary")
    page.route(security, lambda r: r.fulfill(content_type="application/json", body='{0:"fixture-note"}'), times=1)
    read()
    expect(status).to_have_text("Permission inspection unavailable. Invalid JSON response.")
    expect(raw).to_be_empty()
    expect(summary).to_be_empty()
    # Supply wire shapes the native write validator may reject to the shipped parser.
    shapes = [{group: None} for group in ("admins", "members")]
    shapes += [{group: {kind: None}} for group in ("admins", "members") for kind in ("names", "roles")]
    shapes += [{"admins": []}, {"members": {"names": [7]}}, {"readers": {}}]
    for shape in shapes + [{}, {"admins": {"roles": []}}]:
        wire = json.dumps(shape, indent=2) + "\n"
        page.route(security, lambda route: route.fulfill(content_type="application/json", body=wire), times=1)
        read()
        check_raw(wire)
        if shape in shapes:
            expect(raw).to_be_visible()
            expect(summary).to_be_empty()
            expect(status).to_contain_text("Summary unavailable. Inspect the raw JSON.")
        else:
            expect(summary.locator("dd")).to_have_text(["None listed"] * 4)

    # Delay delivery of one real response body after Chromium receives it. Keep
    # the click promise so the stale handler's completion can be checked exactly.
    page.evaluate("""endpoint => {
      const nativeFetch = window.fetch;
      window.fetch = async (input, options) => {
        const response = await nativeFetch(input, options);
        if (response.url === endpoint) {
          window.fetch = nativeFetch;
          const text = await response.text();
          response.text = () => new Promise(resolve => {
            window.heldRead = {signal: options.signal, release: () => resolve(text)};
          });
        }
        return response;
      };
      const button = document.querySelector("#security-read");
      const click = button.onclick;
      button.onclick = event => {
        button.onclick = click;
        window.firstReadDone = click(event);
      };
    }""", security)
    read()
    page.wait_for_function("Boolean(window.heldRead)")
    panel.locator(":scope > summary").press("Enter")
    page.wait_for_function("window.heldRead.signal.aborted")
    expect(raw).to_be_empty()
    expect(status).to_be_empty()
    assert fixture.put(security, data={**config, "custom": {"label": "fresh snapshot"}}).ok
    panel.locator(":scope > summary").press("Enter")
    read()
    new_wire = fixture.get(security).text()
    check_raw(new_wire)
    page.evaluate("async () => { window.heldRead.release(); await window.firstReadDone; }")
    check_raw(new_wire)
    expect(status).to_contain_text("snapshot")
    assert fixture.put(security, data=config).ok

    attempted = {**config, "custom": {"label": "ordinary probe"}}
    denied = page.request.put(security, data=attempted)
    print("Ordinary native GET 200, PUT", denied.status)
    assert denied.status >= 400 and fixture.get(security).json() == config and not writes
    # Membership revoked while the panel is still visible.
    assert fixture.put(security, data={**config, "members": {"names": ["other"]}}).ok
    read()
    expect(status).to_contain_text("HTTP 403")
    expect(raw).to_be_empty()
    assert fixture.put(security, data=config).ok

    # Hold a successful native read while another account replaces the cookie.
    def swap_on_read(route):
        original = route.fetch(max_redirects=0)
        assert original.status == 200
        login(page, curator, password)
        route.fulfill(response=original)
    page.route(security, swap_on_read)
    read()
    expect(page.locator("#account-status")).to_contain_text("account changed")
    expect(raw).to_be_empty()
    expect(panel.locator("#security-summary")).to_be_empty()
    page.unroute(security)

    for account, secret in [(curator, password), (admin, os.environ["DOE_ADMIN_PASSWORD"])]:
        login(page, account, secret)
        open_panel()
        read()
        expect(status).to_contain_text("Read only")
        expect(panel.get_by_role("button")).to_have_count(1)
        check_raw(fixture.get(security).text())
        # Native administrative authority still works outside the inspector.
        assert page.request.put(security, data=config).status == 200

    panel.screenshot(path=evidence / "permissions-desktop.png")
    # The suffix looks like an application name. Only the server knows the exclusion.
    setting = base + "/_node/_local/_config/couchdb/users_db_suffix"
    old = fixture.get(setting)
    assert old.status in (200, 404)
    headers = {"X-Couch-Persist": "false", "Content-Type": "application/json"}
    capability = base + "/_doedb_capabilities/" + quote(database, safe="")
    before = page.request.get(capability)
    assert before.status == 200 and before.json()["operations"] == ["list_documents"]
    try:
        assert fixture.put(setting, data=json.dumps(suffix), headers=headers).ok
        assert page.request.get(capability).status == 404
        open_panel()
        read()
        expect(status).to_contain_text("Read only")
        expect(panel.get_by_role("button")).to_have_count(1)
        check_raw(fixture.get(security).text())
        assert page.request.put(security, data=config).status == 200
        print("Configured users_db_suffix: native capability 200 → 404, native admin security GET/PUT 200")
    finally:
        if old.ok:
            assert fixture.put(setting, data=json.dumps(old.json()), headers=headers).ok
        else:
            assert fixture.delete(setting, headers=headers).ok
    assert page.request.get(capability).status == 200

    # Keep the old response in flight across replacement of its database.
    # An old-only document witnesses the change even when the security body matches.
    assert fixture.put(url + "/original-only", data={"original": True}).ok
    previous = fixture.get(url).json()
    previous_wire = fixture.get(security).text()

    def replace_during_read(route):
        response = route.fetch(max_redirects=0)
        assert response.status == 200 and response.text() == previous_wire
        assert fixture.delete(url).ok
        assert fixture.put(url + "?q=1&n=1").ok
        assert fixture.put(security, data=config).ok
        assert fixture.get(url + "/original-only").status == 404
        current = fixture.get(url).json()
        assert current["cluster"] == previous["cluster"] and current["db_name"] == previous["db_name"]
        assert fixture.get(security).text() == previous_wire
        print("Replacement while UI read was pending: timestamps", previous["instance_start_time"],
              current["instance_start_time"], "identical security and layout")
        route.fulfill(response=response)

    page.route(security, replace_during_read)
    read()
    expect(status).to_contain_text("Read only")
    expect(panel.get_by_role("button")).to_have_count(1)
    page.unroute(security)
    read()
    check_raw(previous_wire)
    assert not writes
    page.set_viewport_size({"width": 360, "height": 740})
    page.emulate_media(color_scheme="dark")
    panel.locator("#security-raw summary").press("Enter")
    raw.focus()
    expect(raw).to_be_focused()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    panel.screenshot(path=evidence / "permissions-mobile.png")

    # The multi-shard layout allows inspection without offering a whole-object edit.
    open_panel(workspace + "-multi")
    panel.locator("#security-read").click()
    expect(status).to_contain_text("Read only")
    expect(raw).to_contain_text("admins")
    expect(panel.get_by_role("button")).to_have_count(1)
    # Legacy readers can control membership even when members is absent.
    assert fixture.put(security, data={"admins": config["admins"], "readers": config["members"]}).ok
    open_panel()
    read()
    expect(status).to_contain_text("Read only")
    expect(status).to_contain_text("Summary unavailable. Inspect the raw JSON.")
    expect(summary).to_be_empty()
    expect(raw).to_be_visible()
    check_raw(fixture.get(security).text())
    expect(panel.get_by_role("button")).to_have_count(1)
    assert not writes
    page.close()


with sync_playwright() as runtime:
    fixture = runtime.request.new_context(http_credentials={"username": admin,
        "password": os.environ["DOE_ADMIN_PASSWORD"], "origin": base, "send": "always"})
    # Check whether two distinct native creations can share instance_start_time.
    witness = base + "/incarnation-" + uuid4().hex
    try:
        # Start near a second boundary to allow both creations in the same second.
        time.sleep(1 - time.time() % 1)
        assert fixture.put(witness + "?q=1&n=1").ok
        stamp = fixture.get(witness).json()["instance_start_time"]
        assert fixture.put(witness + "/old-only", data={}).ok
        assert fixture.delete(witness).ok
        assert fixture.put(witness + "?q=1&n=1").ok
        new_stamp = fixture.get(witness).json()["instance_start_time"]
        assert fixture.get(witness + "/old-only").status == 404
        print("Rapid recreate instance_start_time:", stamp, new_stamp, "same:", stamp == new_stamp)
    finally:
        if fixture.get(witness).ok:
            assert fixture.delete(witness).ok
    user = base + "/_users/org.couchdb.user:" + curator
    try:
        assert fixture.put(user, data={"type": "user", "name": curator, "roles": ["local-curator"], "password": password}).ok
        assert fixture.put(url + "?q=1&n=1").ok
        assert fixture.put(url + "-multi?q=2&n=1").ok
        assert fixture.put(security, data=config).ok
        with runtime.chromium.launch(executable_path=os.getenv("CHROMIUM")) as browser:
            exercise(browser, fixture)
    finally:
        for target in (url, url + "-multi"):
            if fixture.get(target).ok:
                assert fixture.delete(target).ok
        profile = fixture.get(user)
        if profile.ok:
            assert fixture.delete(user + "?rev=" + profile.json()["_rev"]).ok
        fixture.dispose()
print("PASS — read-only native security, caller switch, configured system name and same-name replacement")
