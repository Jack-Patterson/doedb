"""Explicit, allowlisted config reads on a synthetic loopback node."""
import json
import os
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from remove_view import login


def exercise(runtime, base, stack):
    browser = runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"),
                                      ignore_default_args=["--disable-back-forward-cache"])
    stack.callback(browser.close)
    entry = base + "/_utils/v2/"
    root = base + "/_node/_local/_config/"
    settings = {"cluster/q": "1", "cluster/n": "1", "couchdb/max_document_size": "16000000",
                "chttpd/max_http_request_size": None, "chttpd/enable_cors": "false"}
    page = browser.new_page(viewport={"width": 1120, "height": 820})
    requests = []
    def watch(p):
        p.on("request", lambda r: requests.append((r.method, r.url)) if "/_config" in r.url else None)
    watch(page)
    panel = page.locator("#node-settings")
    toggle = panel.locator("summary")
    select = page.locator("#node-key")
    read = page.get_by_role("button", name="Read setting", exact=True)
    status = panel.get_by_role("status")
    result = panel.locator("#node-result")
    value = panel.locator("#node-value")
    login(page.request, base, "DOE_TEST")
    page.goto(entry)
    expect(page.locator("#identity")).to_contain_text(os.environ["DOE_TEST_USER"])
    expect(panel).to_be_hidden()
    assert not requests

    def open_admin():
        login(page.request, base, "DOE_ADMIN")
        page.goto(entry)
        toggle.press("Enter")

    open_admin()
    toggle.press("Tab")
    expect(select).to_be_focused()
    assert select.locator("option").count() == len(settings) and not requests
    for path, wanted in settings.items():
        select.select_option(path)
        before = len(requests)
        with page.expect_response(root + path) as got:
            read.press("Enter")
        native = got.value
        if wanted is None:
            assert native.status == 404 and native.json() == {"error": "not_found", "reason": "unknown_config_value"}
            expect(status).to_contain_text("unset")
            expect(result).to_be_hidden()
        else:
            assert native.status == 200 and native.json() == wanted
            expect(value).to_have_text({"false": "Disabled"}.get(wanted, wanted + (" bytes" if "size" in path else "")))
            expect(panel.locator("#node-path")).to_have_text(path)
        assert requests[before:] == [("GET", root + path)]
    assert len(requests) == len(settings)

    shots = Path(os.environ["DOE_SCREENSHOTS"])
    shots.mkdir(exist_ok=True, parents=True)
    for mode, width in (("light", 1120), ("dark", 360)):
        page.set_viewport_size({"width": width, "height": 820})
        page.emulate_media(color_scheme=mode)
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        panel.screenshot(path=shots / ("settings-" + mode + ".png"))

    marker = "private-fixture-marker"
    path = "couchdb/max_document_size"
    select.select_option(path)
    def reply(body, code=200, media="application/json"):
        page.route(root + path, lambda route: route.fulfill(status=code, content_type=media, body=body), times=1)
        with page.expect_response(root + path):
            read.press("Enter")
    reply('"9007199254740993"')
    expect(value).to_have_text("9007199254740993 bytes")
    for body, code, media in [(json.dumps(marker), 200, "application/json"), ('"12\\n"', 200, "application/json"),
                              ("123", 200, "application/json"), ('"12"' + " "*256, 200, "application/json"),
                              ('"12"', 200, "text/html"), (json.dumps({"reason": marker}), 404, "application/json"),
                              ('{"error":"bad","error":"not_found","reason":"unknown_config_value"}',404,"application/json")]:
        reply(body, code, media)
        expect(status).to_contain_text("Invalid or unsupported")
        expect(value).to_be_empty()
    reply(json.dumps({"reason": marker}), 403)
    expect(status).to_contain_text("denied")
    expect(result).to_be_hidden()
    assert marker not in page.content()
    assert not page.evaluate("m=>[localStorage,sessionStorage].some(s=>JSON.stringify(s).includes(m))", marker)

    # Hold real successful admin responses. No second protected request after a session switch.
    def hold():
        saved = []
        page.evaluate("window.settingHeld = false")
        def intercept(route):
            native = route.fetch(max_redirects=0)
            assert native.status == 200
            saved.append((route, native))
            page.evaluate("window.settingHeld = true")
        page.route(root + path, intercept, times=1)
        read.click()
        page.wait_for_function("window.settingHeld")
        return saved[0]

    route, native = hold()
    panel.get_by_role("button", name="Cancel read").press("Enter")
    route.fulfill(response=native)
    expect(status).to_have_text("Read canceled.")
    expect(read).to_be_focused()
    route, native = hold()
    select.select_option("cluster/q")
    route.fulfill(response=native)
    expect(status).to_be_empty()
    expect(value).to_be_empty()
    select.select_option(path)
    route, native = hold()
    report = page.request.get(base + "/_session").json()
    report["userCtx"]["roles"].append("fixture-extra")
    page.route(base + "/_session", lambda r: r.fulfill(json=report), times=1)
    route.fulfill(response=native)
    expect(page.locator("#account-status")).to_contain_text("roles changed")
    expect(value).to_be_empty()

    open_admin()
    select.select_option(path)
    route, native = hold()
    count = len(requests)
    login(page.request, base, "DOE_TEST")
    route.fulfill(response=native)
    expect(page.locator("#account-status")).to_contain_text("account changed")
    expect(value).to_be_empty()
    assert len(requests) == count

    past = browser.new_page()
    watch(past)
    past.add_init_script("addEventListener('pageshow',e=>{if(e.persisted)sessionStorage.setItem('setting-restored','yes')})")
    login(past.request, base, "DOE_ADMIN")
    past.goto(entry)
    past.locator("#node-settings summary").press("Enter")
    past.locator("#node-read").click()
    expect(past.locator("#node-value")).to_have_text("1")
    count = len(requests)
    past.goto(base + "/_up")
    login(past.request, base, "DOE_TEST")
    past.go_back(wait_until="commit")
    past.wait_for_function("sessionStorage.getItem('setting-restored') === 'yes'")
    expect(past.locator("#node-value")).to_be_empty()
    expect(past.locator("#node-settings")).to_be_hidden()
    assert len(requests) == count and set(requests) == {("GET", root + key) for key in settings}
    print("PASS five exact native GETs, four configured strings and one unset key; no configuration requests on member landing or restoration, all configuration traffic confined to the five allowed GET paths. Controlled invalid, oversized, wide, denied, canceled and late results; actual BFCache and keyboard/viewport coverage.")


if __name__ == "__main__":
    origin = os.environ["DOE_TEST_URL"].rstrip("/")
    if urlsplit(origin).hostname not in ("127.0.0.1", "::1"):
        raise ValueError("Use a disposable loopback node.")
    with sync_playwright() as runtime, ExitStack() as cleanup:
        exercise(runtime, origin, cleanup)
