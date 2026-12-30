"""Run against a disposable single-node server. Never record credential bodies."""
import json
import os
import secrets
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from fixtures import grant_document_reader

base = os.environ["DOE_TEST_URL"].rstrip("/")
entry = base + "/_utils/v2/"
admin = os.environ["DOE_ADMIN_USER"]
member = os.environ["DOE_TEST_USER"]
folder = Path(os.environ["DOE_SCREENSHOTS"])
folder.mkdir(parents=True, exist_ok=True)
tag = uuid4().hex[:10]
prefix = "org.couchdb.user:"
sample = "lake/" + tag + " +雪?#%"
lost = "ledger-" + tag
other = "fresh-" + tag
late = "receipt-" + tag
race = "concurrent-" + tag
db = "directory-" + tag
seed = ["account-" + tag + "-" + str(i).zfill(2) for i in range(21)]


def path(name):
    return base + "/_users/" + quote(prefix + name, safe="")


def signin(ctx, name, pw):
    assert ctx.post(base + "/_session", data={"name": name, "password": pw}).ok


def exercise(browser, f):
    page = browser.new_page(viewport={"width": 1120, "height": 840})
    g = lambda name: page.locator("#users-" + name)
    toggle = page.locator("#user-directory > summary")
    requests = []
    page.on("request", lambda r: requests.append((r.method, r.url)))
    puts = lambda: [url for method, url in requests if method == "PUT"]
    status = g("status")
    def directory():
        page.goto(entry)
        toggle.click()
        expect(status).to_contain_text("Account document names")
    def review(name, roles=""):
        g("start").click()
        g("name").fill(name)
        g("roles").fill(roles)
        g("review").click()
    def confirm(secret):
        expect(g("password")).to_be_visible()
        try:
            g("password").fill(secret)
        except Exception:
            raise AssertionError("Could not fill the credential control") from None
        g("send").click()
    def verify_secret_absent(secret):
        ok = page.evaluate("""s => ![document.documentElement.outerHTML,JSON.stringify(history.state),
          JSON.stringify(localStorage),JSON.stringify(sessionStorage),...Array.from(document.querySelectorAll('input,textarea'), e=>e.value)]
          .some(v=>v.includes(s))""", secret)
        assert ok, "credential retained"
    try:
        signin(page.request, member, os.environ["DOE_TEST_PASSWORD"])
        page.goto(entry)
        expect(page.locator("#identity")).to_contain_text(member)
        expect(toggle).to_be_hidden()
        assert not any("/_users/" in u or "/_config/" in u for _, u in requests)
        assert page.request.get(base + "/_users/_all_docs").status == 401
        assert page.request.put(path(other), data={"type":"user","name":other,"roles":["demo"]}).status in (403,404)
        assert f.head(path(other)).status == 404
        assert page.request.get(base + "/" + db + "/sample").ok

        signin(page.request, admin, os.environ["DOE_ADMIN_PASSWORD"])
        directory()
        page_items = g("names").locator("li").all_text_contents()
        assert len(page_items) == 20
        g("next").click()
        expect(g("names").locator("li").first).not_to_have_text(page_items[0])
        assert set(page_items).isdisjoint(g("names").locator("li").all_text_contents())
        g("refresh").click()
        expect(g("names").locator("li").first).to_have_text(page_items[0])
        toggle.evaluate("e=>e.scrollIntoView({block:'start'})")
        page.screenshot(path=str(folder / "accounts-desktop.png"))

        review(admin)
        expect(status).to_contain_text("configured server administrator")
        assert not puts()
        directory()
        review(seed[0])
        expect(status).to_contain_text("already exists")
        assert not puts()
        directory()
        review(other, "_admin")
        expect(status).to_contain_text("System roles are reserved")
        g("cancel").click()
        review(sample, "field-notes, nightly, field-notes")
        expect(g("target")).to_contain_text(sample)
        expect(g("password")).to_be_focused()
        secret = secrets.token_urlsafe(30)
        confirm(secret)
        expect(status).to_contain_text("Created ordinary account")
        verify_secret_absent(secret)
        assert puts() == [path(sample)]
        ctx = browser.new_context()
        signin(ctx.request, sample, secret)
        user = ctx.request.get(base + "/_session").json()["userCtx"]
        assert user["name"] == sample and user["roles"].count("field-notes") == 2 and user["roles"].count("nightly") == 1
        ctx.close()

        # Another administrator wins after the availability check. No update
        # revision is supplied by the UI and the concurrent document survives.
        review(race)
        revs = []
        def concurrent(route):
            if route.request.method == "PUT":
                res = f.put(path(race), data={"type":"user", "name":race, "roles":["fixture-owner"]})
                assert res.status == 201
                revs.append(res.json()["rev"])
            route.continue_()
        page.route(path(race), concurrent)
        confirm(secrets.token_urlsafe(30))
        expect(status).to_contain_text("HTTP 409")
        assert revs == [json.loads(f.head(path(race)).headers["etag"])]
        assert puts().count(path(race)) == 1
        page.unroute(path(race), concurrent)
        g("check").click()
        expect(status).to_contain_text("An account document exists")
        g("dismiss").click()
        expect(g("start")).to_be_visible()

        # The upstream write commits once. Replace its acknowledgement only.
        review(lost)
        def replace_ack(route):
            if route.request.method != "PUT":
                route.continue_()
                return
            native = route.fetch()
            assert native.status == 201
            route.fulfill(status=502, content_type="application/json", body='{"error":"bad_gateway"}')
        page.route(path(lost), replace_ack)
        secret = secrets.token_urlsafe(30)
        confirm(secret)
        expect(status).to_contain_text("HTTP 502")
        page.unroute(path(lost), replace_ack)
        page.reload()
        toggle.click()
        expect(status).to_contain_text("previous creation")
        expect(g("start")).to_be_hidden()
        g("check").click()
        expect(status).to_contain_text("An account document exists")
        g("dismiss").click()
        expect(g("start")).to_be_visible()
        verify_secret_absent(secret)
        assert puts().count(path(lost)) == 1 and f.head(path(lost)).status == 200

        # An acknowledgement arriving after a silent switch must not clear the
        # original administrator's receipt, even though the user now exists.
        review(late)
        def switch_after_write(route):
            if route.request.method != "PUT":
                route.continue_()
                return
            native = route.fetch()
            assert native.status == 201
            signin(page.request, member, os.environ["DOE_TEST_PASSWORD"])
            route.fulfill(response=native)
        page.route(path(late), switch_after_write)
        confirm(secrets.token_urlsafe(30))
        expect(page.locator("#account-status")).to_contain_text("account changed")
        expect(g("names")).to_be_empty()
        assert puts().count(path(late)) == 1 and f.head(path(late)).status == 200
        page.unroute(path(late), switch_after_write)
        signin(page.request, admin, os.environ["DOE_ADMIN_PASSWORD"])
        page.goto(entry)
        toggle.click()
        expect(status).to_contain_text("previous creation")
        g("check").click()
        expect(status).to_contain_text(late)
        g("dismiss").click()
        expect(g("start")).to_be_visible()

        # A silent cookie switch between review and confirm must send no PUT.
        review(other)
        expect(g("password")).to_be_focused()
        signin(page.request, member, os.environ["DOE_TEST_PASSWORD"])
        secret = secrets.token_urlsafe(30)
        confirm(secret)
        expect(page.locator("#account-status")).to_contain_text("account changed")
        verify_secret_absent(secret)
        assert path(other) not in puts() and f.head(path(other)).status == 404
        signin(page.request, admin, os.environ["DOE_ADMIN_PASSWORD"])
        directory()
        review(other)
        g("password").fill(secret)
        toggle.click()
        expect(g("password")).to_have_value("")
        verify_secret_absent(secret)
        page.set_viewport_size({"width":360, "height":800})
        page.emulate_media(color_scheme="dark")
        toggle.focus()
        toggle.press("Enter")
        expect(g("start")).to_be_visible()
        review(other)
        expect(g("password")).to_be_focused()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        g("confirm").evaluate("e=>e.scrollIntoView({block:'center'})")
        page.screenshot(path=str(folder / "accounts-mobile-dark.png"))
        g("cancel").click()

        # Feed synthetic metadata through the real browser entry point.
        ctx = json.dumps({"name": admin, "roles": ["_admin"]})
        fields = '"ok":true,"userCtx":' + ctx
        method = '"authenticated":"cookie"'
        auth_db = '"authentication_db":"_users"'
        def session(info):
            return '{' + fields + ',"info":{' + info + '}}'
        valid = session(method)
        ambiguous = [
            session(method + ',"authentication_db":"other",' + auth_db),
            session(method + r',"authentication\u005fdb":"other",' + auth_db),
            session('"authenticated":"proxy",' + method),
            valid.replace('"roles":', r'"r\u006fles":[],"roles":'),
            valid.replace('"name":', '"name":"different","name":'),
            valid.replace('"info":', '"info":null,"info":'),
            valid.replace('"ok":', '"ok":false,"ok":'),
            valid + ' ' * (256 * 1024),
        ]
        def guarded_requests(start):
            return [(m,u) for m,u in requests[start:] if '/_users/' in u or '/_node/' in u]
        malformed = [
            '{' + fields + ',"info":' + value + '}' for value in
            ('[]', 'null', 'false', '{"authenticated":false}', '{"authenticated":null}',
             '{"authentication_db":null}', '{"authentication_db":[]}', '{"authentication_handlers":"default"}',
             '{"authentication_handlers":["cookie",null]}')
        ]
        for wire in ambiguous + malformed:
            def substitute(route):
                route.fulfill(body=wire, content_type="application/json")
            page.route("**/_session", substitute)
            captured = len(requests)
            page.reload()
            expect(page.locator("#identity")).to_have_text("Session details unavailable")
            expect(toggle).to_be_hidden()
            assert not guarded_requests(captured)
            page.unroute("**/_session", substitute)

        # Repeated role strings are valid array values. Native user document
        # validation accepts them; only repeated JSON object members are ambiguous.
        def repeated_roles(route):
            report = route.fetch().json()
            report["userCtx"]["roles"].append("_admin")
            route.fulfill(json=report)
        page.route("**/_session", repeated_roles)
        directory()
        page.unroute("**/_session", repeated_roles)

        for node in ["", "not-a-node", "nonode@nohost", "alias@another-host"]:
            def membership(route):
                route.fulfill(json={"all_nodes":[node], "cluster_nodes":[node]})
            page.route("**/_membership", membership)
            captured = len(requests)
            page.reload()
            toggle.click()
            expect(status).to_contain_text("Account management stopped")
            expect(g("start")).to_be_hidden()
            assert not any('/_users/' in u or m == 'PUT' for m,u in requests[captured:])
            page.unroute("**/_membership", membership)

        # A session that becomes ambiguous after review cannot authorize a PUT.
        directory()
        review(other)
        expect(g("password")).to_be_focused()
        def changed_report(route):
            route.fulfill(body=ambiguous[1], content_type="application/json")
        # Exercise central preflight for a newly malformed optional field.
        def malformed_method(route):
            route.fulfill(body=session('"authenticated":false'), content_type="application/json")
        page.route("**/_session", malformed_method)
        captured = len(requests)
        secret = secrets.token_urlsafe(30)
        confirm(secret)
        expect(page.locator("#account-status")).to_contain_text("Could not verify")
        assert not guarded_requests(captured)
        verify_secret_absent(secret)
        page.unroute("**/_session", malformed_method)
        directory()
        review(other)
        expect(g("password")).to_be_focused()
        page.route("**/_session", changed_report)
        captured = len(requests)
        secret = secrets.token_urlsafe(30)
        confirm(secret)
        expect(page.locator("#account-status")).to_contain_text("Could not verify")
        assert not guarded_requests(captured)
        verify_secret_absent(secret)
        page.unroute("**/_session", changed_report)

        # Restore a real cached page after a silent switch. Its secret and
        # directory snapshot are cleared before the new caller sees the page.
        directory()
        review(other)
        expect(g("password")).to_be_focused()
        g("password").fill(secret)
        page.evaluate("""() => addEventListener('pageshow', event => {
          if (event.persisted) sessionStorage.setItem('directory-restored','yes');
        })""")
        page.goto(base + "/_utils/")
        signin(page.request, member, os.environ["DOE_TEST_PASSWORD"])
        page.go_back()
        expect(page.locator("#identity")).to_contain_text(member)
        assert page.evaluate("sessionStorage.getItem('directory-restored')") == "yes"
        expect(toggle).to_be_hidden()
        verify_secret_absent(secret)
        signin(page.request, admin, os.environ["DOE_ADMIN_PASSWORD"])

        # A session report pointing elsewhere must never redirect user operations.
        captured = len(requests)
        # Capture this cookie session once. A fetch inside the route handler
        # can outlive page reload or unroute while the directory is loading.
        native = page.request.get(base + "/_session")
        assert native.ok
        body = native.json()
        assert body["userCtx"]["name"] == admin
        body["info"]["authentication_db"] = "different-store"
        def custom(route):
            route.fulfill(json=body)
        page.route("**/_session", custom)
        page.reload()
        toggle.click()
        expect(status).to_contain_text("outside the supported")
        assert not any("/_users/" in u or "/different-store" in u for _,u in requests[captured:])
        page.unroute("**/_session", custom)

        # Change only the disposable node-local port setting. Clustered-port
        # sessions remain valid, but management must refuse the disagreement.
        setting = base + "/_node/_local/_config/couch_httpd_auth/authentication_db"
        temporary = {"Content-Type":"application/json","X-Couch-Persist":"false"}
        original = f.get(setting).json()
        try:
            assert f.put(setting, data=json.dumps("different-store"), headers=temporary).ok
            captured = len(requests)
            page.reload()
            toggle.click()
            expect(status).to_contain_text("Authentication settings differ")
            expect(g("start")).to_be_hidden()
            assert not any("/_users/" in u or "/different-store" in u for _,u in requests[captured:])
        finally:
            assert f.put(setting, data=json.dumps(original), headers=temporary).ok
        assert all(m != "GET" for m,u in requests if "/_config/admins/" in u or "/_users/org." in u)
        assert all("include_docs=false" in u for m,u in requests if "/_users/_all_docs" in u)
    finally:
        page.close()


with sync_playwright() as p:
    f = p.request.new_context(http_credentials={"username": admin, "password": os.environ["DOE_ADMIN_PASSWORD"],
                                                "origin": base, "send":"always"})
    grant = None
    try:
        assert f.put(base + "/" + db + "?q=1&n=1").ok
        assert f.put(base + "/" + db + "/_security", data={"members":{"names":["another-fixture"]}}).ok
        assert f.put(base + "/" + db + "/sample",data={"sample":True}).ok
        grant = grant_document_reader(f, base, db, member)
        for name in seed:
            assert f.put(path(name), data={"type":"user", "name":name, "roles":[]}).ok
        with p.chromium.launch(executable_path=os.getenv("CHROMIUM"),
                               ignore_default_args=["--disable-back-forward-cache"]) as browser:
            exercise(browser, f)
    finally:
        for name in [*seed, sample, lost, other, late, race]:
            r = f.head(path(name))
            if r.status == 200:
                assert f.delete(path(name), params={"rev":json.loads(r.headers["etag"])}).ok
        if grant:
            f.delete(grant, headers={"X-Couch-Persist":"false"})
        f.delete(base + "/" + db)
        f.dispose()
print("PASS account directory, isolated creation, native roles, recovery and caller controls")
