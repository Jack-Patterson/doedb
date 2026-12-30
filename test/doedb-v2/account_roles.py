"""Use only a disposable standalone native fixture. Do not log account document bodies."""
import json
import os
import secrets
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import quote, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from fixtures import grant_document_reader


def check(runtime, stack):
    base = os.environ["DOE_TEST_URL"].rstrip("/")
    entry = base + "/_utils/v2/"
    admin = runtime.request.new_context(http_credentials={
        "username": os.environ["DOE_ADMIN_USER"], "password": os.environ["DOE_ADMIN_PASSWORD"],
        "origin": base, "send": "always"})
    stack.callback(admin.dispose)
    name = "a+" + uuid4().hex[:8] + "/雪? #"
    account_id = "org.couchdb.user:" + name
    url = base + "/_users/" + quote(account_id, safe="")
    find = base + "/_users/_find"
    private = secrets.token_hex(16)
    password = secrets.token_urlsafe(32)
    roles = ["night shift", "field team", "night shift"]
    assert admin.put(url, data={"name": name, "type": "user", "roles": roles,
                                "custom": private, "password": password}).status == 201

    def cleanup():
        for _ in range(2):
            head = admin.head(url)
            if head.status == 404:
                break
            assert head.status == 200
            assert admin.delete(url, params={"rev": json.loads(head.headers["etag"])}).ok
        assert admin.head(url).status == 404
    stack.callback(cleanup)
    original = admin.get(url).json()
    assert {"salt", "derived_key", "custom"} <= original.keys()
    auth = runtime.request.new_context()
    stack.callback(auth.dispose)
    assert auth.post(base + "/_session", data={"name": name, "password": password}).ok
    assert set(auth.get(base + "/_session").json()["userCtx"]["roles"]) == set(roles)

    browser = runtime.chromium.launch(executable_path=os.environ.get("CHROMIUM"),
                                      ignore_default_args=["--disable-back-forward-cache"])
    stack.callback(browser.close)
    page = browser.new_page(viewport={"width": 1100, "height": 850})
    page.add_init_script("addEventListener('pageshow', e => {if(e.persisted) sessionStorage.setItem('fixture.roleRestored','yes')})")
    status = page.locator("#users-status")
    snapshot = page.locator("#users-snapshot")
    heading = page.locator("#users-role-heading")
    toggle = page.locator("#user-directory > summary")
    select = page.get_by_role("button", name="Inspect roles for " + name, exact=True)
    projected_fields = ["_id", "_rev", "name", "type", "roles"]
    query = {"selector": {"_id": {"$eq": account_id}}, "fields": projected_fields + ["_conflicts"],
             "conflicts": True, "limit": 1}
    observed = []
    page.on("request", lambda r: observed.append((r.method, urlsplit(r.url).path)))
    def login(who):
        assert page.request.post(base + "/_session", data={
            "name": os.environ[who + "_USER"], "password": os.environ[who + "_PASSWORD"]}).ok
    def open_list():
        page.goto(entry)
        toggle.click()
        expect(select).to_be_visible()
    login("DOE_TEST")
    page.goto(entry)
    expect(page.locator("#user-directory")).to_be_hidden()
    assert not any(path.startswith("/_users") for _, path in observed)
    assert page.request.post(find, data=query).status == 403
    database = "role-observation-" + uuid4().hex
    db = base + "/" + database
    assert admin.put(db + "?q=1&n=1").status == 201
    stack.callback(admin.delete, db)
    assert admin.put(db + "/_security", data={"members": {"roles": ["synthetic-reader"]}}).ok
    assert admin.put(db + "/sample", data={"sample": True}).ok
    grant = grant_document_reader(admin, base, database, os.environ["DOE_TEST_USER"])
    stack.callback(admin.delete, grant, headers={"X-Couch-Persist": "false"})
    assert page.request.get(db + "/sample").ok
    assert page.request.post(find, data=query).status == 403
    login("DOE_ADMIN")
    open_list()
    select.focus()
    with page.expect_response(find) as result:
        select.press("Enter")
    assert result.value.request.post_data_json == query
    assert result.value.json()["docs"] == [{k: original[k] for k in projected_fields}]
    expect(heading).to_be_focused()
    expect(snapshot).to_contain_text(account_id)
    expect(snapshot).to_contain_text(original["_rev"])
    assert [json.loads(x) for x in page.locator("#users-role-values li").all_text_contents()] == roles
    safe = page.evaluate("() => [document.documentElement.outerHTML,JSON.stringify(sessionStorage),JSON.stringify(localStorage),JSON.stringify(history.state)].join(' ')")
    assert all(s not in safe for s in [password, private, original["salt"], original["derived_key"]])
    shots = Path(os.environ["DOE_SCREENSHOTS"])
    shots.mkdir(parents=True, exist_ok=True)
    snapshot.screenshot(path=shots / "roles-desktop.png")
    page.set_viewport_size({"width": 360, "height": 800})
    page.emulate_media(color_scheme="dark")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    snapshot.screenshot(path=shots / "roles-dark-360.png")

    projected = {k: original[k] for k in projected_fields}
    for data in [{"docs": []}, {"docs": [{**projected, "roles": None}]},
                 {"docs": [{**projected, "custom": private}]}, {"docs": [{**projected, "_id": "other"}]}]:
        open_list()
        page.route(find, lambda r: r.fulfill(json=data), times=1)
        select.click()
        expect(status).to_contain_text("No current account" if data["docs"] == [] else "Unsupported account")
        expect(snapshot).to_be_hidden()
        assert private not in page.content()

    open_list()
    # An otherwise valid response with conflicting roles must not become a snapshot.
    wire = json.dumps({"docs": [projected]}).replace('"roles":', '"roles":[],"r\\u006fles":')
    page.route(find, lambda r: r.fulfill(content_type="application/json", body=wire), times=1)
    select.click()
    expect(status).to_contain_text("ambiguous")
    expect(snapshot).to_be_hidden()

    open_list()
    calls = []
    def config_changes(route):
        calls.append(True)
        if len(calls) == 1:
            route.continue_()
        else:
            route.fulfill(json="other-authentication-store")
    setting = base + "/_node/_local/_config/couch_httpd_auth/authentication_db"
    page.route(setting, config_changes)
    select.click()
    expect(status).to_contain_text("Authentication settings differ")
    expect(snapshot).to_be_hidden()
    page.unroute(setting, config_changes)

    open_list()
    def changed_session(route):
        response = route.fetch()
        assert response.ok
        def changed(check):
            real = check.fetch()
            data = real.json()
            data["userCtx"]["roles"].append("synthetic-extra-role")
            check.fulfill(response=real, json=data)
            real.dispose()
        page.route(base + "/_session", changed, times=1)
        route.fulfill(response=response)
        response.dispose()
    page.route(find, changed_session, times=1)
    select.click()
    expect(page.locator("#account-status")).to_contain_text("previous workspace is closed")
    expect(snapshot).to_be_hidden()
    open_list()
    def switch(route):
        response = route.fetch()
        assert response.ok
        login("DOE_TEST")
        route.fulfill(response=response)
        response.dispose()
    page.route(find, switch, times=1)
    select.click()
    expect(page.locator("#account-status")).to_contain_text("account changed")
    expect(snapshot).to_be_hidden()
    expect(page.locator("#users-account-id")).to_be_empty()
    login("DOE_ADMIN")
    open_list()
    select.click()
    expect(heading).to_be_focused()
    page.goto(base + "/_up")
    login("DOE_TEST")
    page.go_back()
    expect(snapshot).to_be_hidden()
    assert not page.locator("#users-account-id").all_text_contents() or page.locator("#users-account-id").inner_text() == ""
    print("Role snapshot history pageshow.persisted:", page.evaluate("sessionStorage.getItem('fixture.roleRestored') === 'yes'"))
    assert not any(m in ("PUT", "DELETE", "PATCH") for m, _ in observed)
    assert not any(m == "GET" and p.startswith("/_users/org.") for m, p in observed)
    assert admin.get(url).json() == original
    # Only this admin-side fixture mutates roles; the browser sent no account writes.
    before = {k: v for k, v in original.items() if k not in ("roles", "_rev")}
    granted = {**original, "roles": roles + ["synthetic-reader"]}
    assert admin.put(url, data=granted).status == 201
    assert admin.put(url, data=granted).status == 409
    current = admin.get(url).json()
    assert {k: v for k, v in current.items() if k not in ("roles", "_rev")} == before
    assert auth.post(base + "/_session", data={"name": name, "password": password}).ok
    assert "synthetic-reader" in auth.get(base + "/_session").json()["userCtx"]["roles"]
    assert auth.get(db + "/sample").ok
    assert admin.put(url, data={**current, "roles": roles}).ok
    restored = admin.get(url).json()
    assert restored["roles"] == roles and {k: v for k, v in restored.items() if k not in ("roles", "_rev")} == before
    # After removal, only the administrator observes or changes the fixture.
    sibling = "1-" + uuid4().hex
    assert admin.post(base + "/_users/_bulk_docs", data={
        "new_edits": False, "docs": [{**restored, "_rev": sibling, "roles": ["fixture-sibling"]}]}).ok
    projected_conflict = admin.post(find, data=query).json()["docs"][0]
    assert projected_conflict["_conflicts"] == [sibling]
    login("DOE_ADMIN")
    open_list()
    select.click()
    expect(status).to_contain_text("Unsupported account")
    expect(snapshot).to_be_hidden()
    print("PASS native projected roles, duplicate order, exact revision, other-account denial, held account switch, history, zero document writes and unchanged complete record.")


if __name__ == "__main__":
    with sync_playwright() as runtime, ExitStack() as stack:
        check(runtime, stack)
