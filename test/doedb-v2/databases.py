"""Exercise catalog, known-name access and native database creation on a disposable fork."""
import json
import os
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

base = os.environ["DOE_TEST_URL"].rstrip("/")
landing = base + "/_utils/v2/"
admin, member = os.environ["DOE_ADMIN_USER"], os.environ["DOE_TEST_USER"]
prefix = "catalog-" + uuid4().hex
ordinary, partitioned, lost, absent = [prefix + suffix for suffix in ("/notes+1", "-parts", "-unknown", "-missing")]
control = prefix + "-native"
conflicted, accepted = prefix + "-conflict", prefix + "-accepted"
evidence = Path(os.environ["DOE_SCREENSHOTS"])
evidence.mkdir(parents=True, exist_ok=True)


def endpoint(name):
    return base + "/" + quote(name, safe="")


def login(page, administrator):
    account = admin if administrator else member
    password = os.environ["DOE_ADMIN_PASSWORD" if administrator else "DOE_TEST_PASSWORD"]
    assert page.request.post(base + "/_session", data={"name": account, "password": password}).ok


def details_history(browser, pending):
    page = browser.new_page()
    url = landing + "?db=private"
    login(page, True)
    page.add_init_script("""if (location.search === '?db=private') {
      addEventListener('pageshow', e => { if (e.persisted) sessionStorage.setItem('details-restored', 'true'); });
    }""")
    page.goto(url)
    details = page.locator("#db-info")
    toggle = details.locator("summary")
    expect(toggle).to_be_visible()
    if pending:
        # Hold delivery of an actual GET result after the network has settled,
        # so Chromium can cache the page while its details task is suspended.
        page.evaluate("""() => {
          const fetchNative = window.fetch;
          window.fetch = async (...args) => {
            const response = await fetchNative(...args);
            if (new URL(response.url).pathname === '/private') {
              window.fetch = fetchNative;
              window.detailsSignal = args[1].signal;
              await new Promise(resolve => { window.releaseDetails = resolve; });
            }
            return response;
          };
        }""")
    toggle.click()
    if pending:
        page.wait_for_function("typeof releaseDetails === 'function'")
    else:
        expect(details).to_contain_text("Documents:")
    page.evaluate("""() => addEventListener('pagehide', () => {
      const panel = document.querySelector('#db-info');
      sessionStorage.setItem('details-hidden', JSON.stringify(
        [panel.open, panel.querySelector('p').textContent, window.detailsSignal?.aborted ?? null]));
    }, {once: true})""")
    page.goto(landing)
    assert page.evaluate("JSON.parse(sessionStorage.getItem('details-hidden'))") == [False, "", True if pending else None]
    login(page, False)
    page.evaluate("sessionStorage.removeItem('details-restored'); history.back()")
    expect(page).to_have_url(url)
    # A cached page checks its caller while covered. The changed account gets
    # a fresh workspace on the same URL, even when the old page was restored.
    expect(page.locator("#status")).to_contain_text("does not have access")
    restored = page.evaluate("sessionStorage.getItem('details-restored') === 'true'")
    print(f"Details history pending={pending}, pageshow.persisted={restored}")
    assert not details.evaluate("el => el.open")
    expect(details.locator("p")).to_have_text("")
    expect(toggle).to_be_hidden()
    assert page.evaluate("typeof window.releaseDetails === 'undefined'")
    page.close()
    return restored


def exercise(browser, fixture):
    page = browser.new_page(viewport={"width": 1160, "height": 780})
    def button(name):
        return page.get_by_role("button", name=name, exact=True)
    message = page.locator("#db-message")
    writes = []
    page.on("request", lambda r: writes.append((r.method, r.url, r.post_data)) if r.method != "GET" else None)

    def review(name, kind="ordinary"):
        button("Create database").press("Enter")
        page.get_by_label("New database name").fill(name)
        page.get_by_label("Database type").select_option(kind)
        button("Review creation").click()
        expect(message).to_contain_text(f"Create {kind} database “{name}”?")
        expect(button("Back")).to_be_focused()

    def send(name, status, kind="ordinary"):
        url = endpoint(name) + ("?partitioned=true" if kind == "partitioned" else "")
        before = len(writes)
        with page.expect_response(lambda r: r.url == url and r.request.method == "PUT") as answer:
            button("Confirm creation").press("Enter")
        assert answer.value.status == status, (answer.value.status, answer.value.text())
        assert writes[before:] == [("PUT", url, None)]
        return answer.value

    def check_as_original_caller(name, code):
        before = list(writes)
        def switch_after_read(route):
            original = route.fetch(max_redirects=0)
            assert original.status == code
            login(page, False)
            route.fulfill(response=original)
        page.route(endpoint(name), switch_after_read)
        button("Check current database").click()
        expect(page.locator("#account-status")).to_contain_text("account changed")
        expect(button("Create database")).to_be_hidden()
        page.unroute(endpoint(name))
        login(page, True)
        page.reload()
        expect(message).to_contain_text(name)
        expect(button("Create database")).to_be_hidden()
        with page.expect_response(lambda r: r.url == endpoint(name) and r.status == code):
            button("Check current database").click()
        assert writes == before

    login(page, False)
    page.goto(landing)
    expect(page.locator("#status")).to_contain_text("Directory access is restricted")
    expect(page.get_by_label("Open a database by name")).to_be_visible()
    page.get_by_label("Open a database by name").fill("project")
    button("Open database").click()
    page.locator("#db-info summary").click()
    expect(page.locator("#db-info")).to_contain_text("Documents: 33")
    page.goto(landing)
    review(absent)
    denial = send(absent, 401)
    expect(message).to_contain_text(denial.json()["reason"])
    assert fixture.get(endpoint(absent)).status == 404

    # Both a changed caller before opening and a changed caller after review must stop.
    login(page, True)
    button("Create database").click()
    expect(page.locator("#account-status")).to_contain_text("account changed")
    page.reload()
    review(absent)
    login(page, False)
    button("Confirm creation").click()
    expect(page.locator("#account-status")).to_contain_text("account changed")
    assert len(writes) == 1
    login(page, True)
    page.reload()
    expect(page.locator("#status")).to_contain_text("database names")
    button("Create database").click()
    for invalid in ("", "_users", "../a", "BAD", "foo/_users"):
        page.get_by_label("New database name").fill(invalid)
        button("Review creation").press("Enter")
        expect(message).to_contain_text("Enter an application database name")
        expect(button("Confirm creation")).to_be_hidden()
    button("Cancel").click()
    review(ordinary)
    button("Back").click()
    button("Cancel").click()
    assert len(writes) == 1
    review(ordinary)
    page.screenshot(path=str(evidence / "create-db-desktop.png"))
    send(ordinary, 201)
    expect(message).to_contain_text("Created " + ordinary)
    info = fixture.get(endpoint(ordinary)).json()
    assert fixture.put(endpoint(control)).status == 201
    native_cluster = fixture.get(endpoint(control)).json()["cluster"]
    defaults = {key: native_cluster[key] for key in ("q", "n")}
    assert {key: info["cluster"][key] for key in defaults} == defaults
    print("Native and V2 database defaults:", defaults)
    assert info["db_name"] == ordinary and not info["props"].get("partitioned") and info["doc_count"] == 0
    message.get_by_role("link", name="Open " + ordinary).click()
    summary = page.locator("#db-info summary")
    expect(summary).to_be_visible()
    summary.focus()
    expect(summary).to_be_focused()
    summary.press("Enter")
    expect(page.locator("#db-info")).to_contain_text("Ordinary database · Documents: 0")
    # Withhold an earlier details response, then close and reopen. A fresh
    # response must win even if the older request is released last.
    details = page.locator("#db-info")
    toggle = details.locator("summary")
    toggle.click()
    held = []
    def hold_details(route):
        held.append(route)
        page.evaluate("n => window.heldDetails = n", len(held))
    page.route(endpoint(ordinary), hold_details)
    toggle.click()
    page.wait_for_function("window.heldDetails === 1")
    toggle.click()
    toggle.click()
    page.wait_for_function("window.heldDetails === 2")
    held[1].fulfill(response=held[1].fetch(max_redirects=0))
    expect(details).to_contain_text("Documents: 0")
    held[0].fulfill(json={**info, "doc_count": 999})
    page.unroute(endpoint(ordinary))
    expect(details).to_contain_text("Documents: 0")

    # A real account change after the native GET must suppress its details.
    toggle.click()
    def switch_on_details(route):
        answer = route.fetch(max_redirects=0)
        assert answer.status == 200
        login(page, False)
        route.fulfill(response=answer)
    page.route(endpoint(ordinary), switch_on_details)
    toggle.click()
    expect(page.locator("#account-status")).to_contain_text("account changed")
    expect(details).not_to_contain_text("Documents: 0")
    page.unroute(endpoint(ordinary))
    login(page, True)
    page.goto(landing)
    review(ordinary)
    conflict = send(ordinary, 412)
    expect(message).to_contain_text(conflict.json()["reason"])
    expect(message).to_contain_text("HTTP 412")
    expect(button("Create database")).to_be_hidden()
    button("Check current database").click()
    expect(message).to_contain_text("currently exists")

    page.set_viewport_size({"width": 360, "height": 740})
    page.emulate_media(color_scheme="dark")
    review(partitioned, "partitioned")
    page.screenshot(path=str(evidence / "create-db-mobile.png"))
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    send(partitioned, 201, "partitioned")
    expect(message).to_contain_text("Created " + partitioned)
    partition_info = fixture.get(endpoint(partitioned)).json()
    assert partition_info["props"]["partitioned"] is True
    assert {key: partition_info["cluster"][key] for key in defaults} == defaults
    message.get_by_role("link", name="Open " + partitioned).click()
    page.locator("#db-info summary").click()
    expect(page.locator("#db-info")).to_contain_text("Partitioned database · Documents: 0")
    page.goto(landing)

    # Commit one native write, then substitute a gateway error for the browser.
    def lost_ack(route):
        assert route.fetch(max_redirects=0).status == 201
        route.fulfill(status=502, json={"error": "bad_gateway"})

    review(lost)
    page.route(endpoint(lost), lost_ack)
    send(lost, 502)
    expect(message).to_contain_text("unconfirmed")
    page.unroute(endpoint(lost))
    page.reload()
    expect(button("Create database")).to_be_hidden()
    expect(message).to_contain_text(lost)
    page.route(endpoint(lost), lambda route: route.fulfill(status=503, json={"error": "unavailable"}))
    button("Check current database").click()
    expect(message).to_contain_text("Could not verify")
    expect(button("Create database")).to_be_hidden()
    page.unroute(endpoint(lost))
    duplicate_name = '{"db_name":"other","db_name":' + json.dumps(lost) + '}'
    page.route(endpoint(lost), lambda r: r.fulfill(content_type="application/json", body=duplicate_name), times=1)
    button("Check current database").click()
    expect(message).to_contain_text("Could not verify")
    expect(button("Create database")).to_be_hidden()
    with page.expect_response(lambda r: r.url == endpoint(lost) and r.request.method == "GET"):
        button("Check current database").click()
    expect(message).to_contain_text("currently exists")
    assert fixture.get(endpoint(lost)).json()["doc_count"] == 0
    assert len(writes) == 5

    # These responses represent distributed outcomes on a single-node fixture.
    for name, code, answer in [(conflicted, 409, {"error": "conflict", "reason": "Shard map conflict."}),
                               (accepted, 202, {"ok": True})]:
        before = len(writes)
        def replace_ack(route):
            assert route.fetch(max_redirects=0).status == 201
            route.fulfill(status=code, json=answer)
        review(name)
        page.route(endpoint(name), replace_ack)
        send(name, code)
        expect(message).to_contain_text(f"HTTP {code}")
        expect(button("Create database")).to_be_hidden()
        page.unroute(endpoint(name))
        page.reload()
        expect(message).to_contain_text(name)
        if code == 409:
            check_as_original_caller(name, 200)
        else:
            button("Check current database").click()
        expect(message).to_contain_text("currently exists")
        assert len(writes) == before + 1 and fixture.get(endpoint(name)).json()["doc_count"] == 0

    # No backend write for this lost connection. A fresh 404 is required to restart.
    review(absent)
    page.route(endpoint(absent), lambda route: route.abort())
    button("Confirm creation").click()
    expect(message).to_contain_text("unconfirmed")
    page.unroute(endpoint(absent))
    check_as_original_caller(absent, 404)
    expect(message).to_contain_text("not found on this check. The prior creation may still be in flight.")
    review(absent)
    button("Back").click()
    button("Cancel").click()
    assert len(writes) == 8 and fixture.get(endpoint(absent)).status == 404
    page.close()


with sync_playwright() as runtime:
    fixture = runtime.request.new_context(http_credentials={"username": admin,
        "password": os.environ["DOE_ADMIN_PASSWORD"], "origin": base, "send": "always"})
    try:
        with runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"),
                                     ignore_default_args=["--disable-back-forward-cache"]) as browser:
            exercise(browser, fixture)
            settled = details_history(browser, pending=False)
            delayed = details_history(browser, pending=True)
            assert settled or delayed, "Chromium did not exercise BFCache restoration"
    finally:
        for db_name in (ordinary, partitioned, lost, absent, control, conflicted, accepted):
            if fixture.get(endpoint(db_name)).ok:
                assert fixture.delete(endpoint(db_name)).ok
        fixture.dispose()
print("PASS — database inventory, native ordinary and partitioned creation, denial and lost acknowledgement")
