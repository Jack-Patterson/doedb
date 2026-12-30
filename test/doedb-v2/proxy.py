"""Signed-proxy profile regression on a disposable, loopback-only native server."""
import os
from contextlib import ExitStack
from urllib.parse import quote, urlencode, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def browser_page(browser, base, headers):
    context = browser.new_context(service_workers="block")
    # Supply the disposable proxy identity only on the native fixture origin.
    def native_request(route):
        if not route.request.url.startswith(base + "/"):
            route.abort()
            return
        # Playwright header overrides can follow redirects. Stop at the first response.
        upstream = route.fetch(headers={**route.request.headers, **headers},
                               max_redirects=0, max_retries=0)
        try:
            if 300 <= upstream.status < 400:
                route.abort()
            else:
                route.fulfill(response=upstream)
        finally:
            upstream.dispose()
    context.route("**/*", native_request)
    return context.new_page()


def check_rejected_token(runtime, base, headers):
    # An isolated context has neither Basic credentials nor an existing session cookie.
    probe = runtime.request.new_context(max_redirects=0)
    try:
        # One encoded byte cannot be a complete signature under the fixture profile.
        response = probe.get(base + "/_session", headers={**headers, "X-Auth-CouchDB-Token": "00"})
        assert response.status == 200
        anonymous = response.json()
        assert anonymous["userCtx"] == {"name": None, "roles": []}
        assert "authenticated" not in anonymous["info"]
    finally:
        probe.dispose()


def remove_fixture(admin, db):
    state = admin.get(db)
    if state.status == 404:
        return
    assert state.status == 200 and state.json()["db_name"] == db.rsplit("/", 1)[1]
    assert admin.delete(db).ok
    assert admin.get(db).status == 404


def reserve_fixture(resources, admin, db):
    absent = admin.get(db)
    if absent.status != 404 or absent.json().get("error") != "not_found":
        raise ValueError("Fixture database was not confirmed absent.")
    # Cover unexpected member creation and all later failures on this isolated database.
    resources.callback(remove_fixture, admin, db)


def exercise(runtime, base, resources):
    user = os.environ["DOE_TEST_PROXY_USER"]
    role = os.environ["DOE_TEST_PROXY_ROLE"]
    proxy_admin = os.environ["DOE_TEST_PROXY_ADMIN_USER"]
    if not user or not proxy_admin or proxy_admin == user or not role or "," in role or role.startswith("_"):
        raise ValueError("Supply distinct fixture users and one ordinary application role.")
    headers = {"X-Auth-CouchDB-UserName": user, "X-Auth-CouchDB-Roles": role,
               "X-Auth-CouchDB-Token": os.environ["DOE_TEST_PROXY_TOKEN"]}
    admin = runtime.request.new_context(http_credentials={
        "origin": base, "send": "always", "username": os.environ["DOE_ADMIN_USER"],
        "password": os.environ["DOE_ADMIN_PASSWORD"]}, max_redirects=0)
    resources.callback(admin.dispose)
    config = base + "/_node/_local/_config/chttpd_auth/"
    setting = admin.get(config + "proxy_use_secret")
    if setting.status != 200 or setting.json() != "true" or admin.head(config + "secret").status != 200:
        raise ValueError("Fixture requires explicit signed proxy configuration.")
    admin_headers = {"X-Auth-CouchDB-UserName": proxy_admin, "X-Auth-CouchDB-Roles": "_admin",
                     "X-Auth-CouchDB-Token": os.environ["DOE_TEST_PROXY_ADMIN_TOKEN"]}
    for identity in (headers, admin_headers):
        check_rejected_token(runtime, base, identity)
    signed = runtime.request.new_context(extra_http_headers=headers, max_redirects=0)
    resources.callback(signed.dispose)
    database = "proxy-member-" + uuid4().hex
    db = base + "/" + database
    key = "record/α +%"
    document = db + "/" + quote(key, safe="")
    security = db + "/_security"
    capability = base + "/_doedb_capabilities/" + database
    session = signed.get(base + "/_session").json()
    assert session["userCtx"] == {"name": user, "roles": [role]}
    assert session["info"]["authenticated"] == "proxy"
    assert session["info"]["authentication_handlers"] == ["cookie", "proxy", "default"]
    reserve_fixture(resources, admin, db)
    assert signed.put(db + "?q=1&n=1").status in (401, 403)
    assert admin.get(db).status == 404
    # Independently provisioned test administrator. Verify the native session before creation.
    privileged = runtime.request.new_context(extra_http_headers=admin_headers, max_redirects=0)
    resources.callback(privileged.dispose)
    report = privileged.get(base + "/_session").json()
    assert report["info"]["authenticated"] == "proxy"
    assert report["userCtx"] == {"name": proxy_admin, "roles": ["_admin"]}
    assert privileged.put(db + "?q=1&n=1").status == 201
    assert admin.get(db).json()["db_name"] == database
    policy = {"members": {"roles": [role]}}
    assert admin.put(security, data=policy).status == 200
    for endpoint in [capability, capability + "?" + urlencode({"doc_id": key})]:
        for caller in [admin, signed]:
            report = caller.get(endpoint)
            assert report.status == 404 and report.json() == {"error": "not_found"}
    with runtime.chromium.launch(executable_path=os.environ.get("CHROMIUM")) as browser:
        admin_page = browser_page(browser, base, admin_headers)
        sensitive = []
        def track(request):
            path = urlsplit(request.url).path
            if path.startswith("/_users") or "/_config/" in path:
                sensitive.append(path)
        admin_page.on("request", track)
        admin_page.goto(base + "/_utils/v2/")
        expect(admin_page.locator("#identity")).to_contain_text(proxy_admin)
        panel = admin_page.locator("#user-directory")
        panel.locator("summary").click()
        expect(panel.locator("#users-status")).to_contain_text("outside the supported account directory")
        expect(panel.locator("#users-tools")).to_be_hidden()
        expect(panel.locator("#users-names li")).to_have_count(0)
        admin_page.context.close()
        assert not sensitive
        page = browser_page(browser, base, headers)
        with page.expect_response(lambda r: urlsplit(r.url).path == "/_all_dbs") as catalog:
            page.goto(base + "/_utils/v2/")
        assert catalog.value.status in (401, 403)
        expect(page.locator("#identity")).to_contain_text(user)
        expect(page.locator("#user-directory")).to_be_hidden()
        expect(page.locator("#open")).to_be_visible()
        page.locator("#database").fill(database)
        page.locator("#open button").click()
        panel = page.locator("#security")
        panel.locator(":scope > summary").click()
        panel.locator("#security-read").click()
        expect(panel.locator("#security-status")).to_contain_text("Read only")
        security_wire = admin.get(security).text()
        expect(panel.locator("#security-object")).to_have_text(security_wire)
        assert panel.locator("#security-object").text_content() == security_wire
        existing = "original"
        assert admin.put(db + "/" + existing, data={"marker": "native fixture"}).status == 201
        page.reload()
        page.get_by_role("link", name=existing, exact=True).click()
        expect(page.locator("#document-json")).to_contain_text("native fixture")
        expect(page.locator("#edit-hint")).to_contain_text("Edit capability unavailable")
        page.locator("#new-document").click()
        page.locator("#document-id").fill(key)
        draft = page.locator("#draft")
        def document_put(response):
            return response.request.method == "PUT" and response.url.split("?", 1)[0] == document

        for value, operation in [(9007199254740993, "create"), (9007199254740995, "edit")]:
            if operation == "edit":
                page.locator("#edit-document").click()
            draft.fill('{"reading":' + str(value) + '}')
            with page.expect_response(document_put) as put:
                page.locator("#save-document").click()
            assert put.value.status == 201
            saved = admin.get(document).json()
            assert saved["reading"] == value
            assert saved["_rev"].startswith("1-" if operation == "create" else "2-")
            expect(page.locator("#document-json")).to_contain_text(str(value))
            expect(page.locator("#edit-hint")).to_contain_text("Edit capability unavailable")
        page.locator("#edit-document").click()
        draft.fill('{"reading":0}')
        # Administrative revocation after opening the editor. The proxy identity is unchanged.
        assert admin.put(security, data={"members": {"names": ["different-fixture-member"]}}).ok
        with page.expect_response(document_put) as denied:
            page.locator("#save-document").click()
        assert denied.value.status == 403
        expect(page.locator("#editor-message")).to_contain_text("server denied")
        expect(draft).to_have_value('{"reading":0}')
        expect(page.locator("#save-document")).to_be_disabled()
        assert admin.get(document).json() == saved
        for url in [document, db + "/_all_docs", security]:
            assert signed.get(url).status == 403
        assert signed.delete(document + "?" + urlencode({"rev": saved["_rev"]})).status == 403
        assert admin.get(document).json() == saved
        assert admin.put(security, data=policy).status == 200
        page.goto(base + "/_utils/v2/?" + urlencode({"db": database, "doc": key}))
        expect(page.locator("#document-json")).to_contain_text(str(saved["reading"]))
        page.locator("#edit-document").click()
        page.locator("#delete-document").click()
        with page.expect_response(lambda r: r.request.method == "DELETE") as removed:
            page.locator("#confirm-delete").click()
        assert removed.value.status == 200 and removed.value.json()["id"] == key
        expect(page.locator("#detail-status")).to_have_text("No current document was returned.")
        assert admin.get(document).status == 404
        assert admin.get(db + "/" + existing).json()["marker"] == "native fixture"


if __name__ == "__main__":
    base = os.environ["DOE_TEST_URL"].rstrip("/")
    origin = urlsplit(base)
    if (origin.scheme != "http" or origin.hostname not in ("127.0.0.1", "::1") or
            origin.username is not None or origin.password is not None or
            origin.path or origin.query or origin.fragment):
        raise ValueError("This test requires a disposable loopback HTTP origin.")
    with sync_playwright() as runtime, ExitStack() as resources:
        exercise(runtime, base, resources)
    print("PASS signed proxy: known database, permissions snapshot, exact CRUD, native denial after revocation")
