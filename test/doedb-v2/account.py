"""Exercise native account/session behavior on a disposable fork release."""
import base64
import os
from pathlib import Path
from urllib.parse import quote, urlencode
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

base = os.environ["DOE_TEST_URL"].rstrip("/")
admin, member = os.environ["DOE_ADMIN_USER"], os.environ["DOE_TEST_USER"]
db = "accounts-" + uuid4().hex
part = "one/+雪"
doc = part + ":record"
url = base + "/" + db
entry = base + "/_utils/v2/?" + urlencode({"db": db, "partition": part, "doc": doc}) + "#field=val"
global_entry = base + "/_utils/v2/?" + urlencode({"db": db, "doc": doc})
session = base + "/_session"
evidence = Path(os.environ["DOE_SCREENSHOTS"])
evidence.mkdir(parents=True, exist_ok=True)


def login(page, user):
    key = "DOE_ADMIN_PASSWORD" if user == admin else "DOE_TEST_PASSWORD"
    assert page.request.post(session, data={"name": user, "password": os.environ[key]}).ok


def exercise(browser):
    context = browser.new_context(viewport={"width": 1160, "height": 780})
    context.add_init_script("addEventListener('pageshow', e => sessionStorage.setItem('test.account.bfcache', e.persisted))")
    page = context.new_page()
    deletes = []
    page.on("request", lambda r: deletes.append(r.url) if r.method == "DELETE" else None)
    def g(id):
        return page.locator("#" + id)
    def enter_account(location, user=member):
        login(page, user)
        page.goto(location)
        expect(g("document-json")).to_contain_text("9007199254740993")
        g("open-account").click()
        expect(g("account-remove")).to_be_visible()
        expect(g("document-json")).to_have_count(0)
        assert page.url == location

    # Cancel leaving a live query draft, then explicitly discard it before
    # opening a fresh session-only document on exactly the same URL.
    login(page, member)
    page.goto(entry)
    expect(g("document-json")).to_contain_text("9007199254740993")
    g("explain").locator("summary").click()
    draft = '{"selector":{"val":9007199254740993},"limit":1}'
    g("query").fill(draft)
    g("explain").locator("summary").click()
    page.once("dialog", lambda d: d.dismiss())
    g("open-account").click()
    g("explain").locator("summary").click()
    expect(g("query")).to_have_value(draft)
    g("query").press("Control+a")
    assert g("query").evaluate("el => el.selectionEnd - el.selectionStart") == len(draft)
    page.once("dialog", lambda d: d.accept())
    g("open-account").click()
    expect(g("account-status")).to_have_text("Signed in as " + member)
    expect(g("account-details")).to_contain_text("Session cookie")
    expect(g("document-json")).to_have_count(0)
    assert not deletes
    page.screenshot(path=evidence / "account-desktop.png")
    g("account-return").click()
    expect(g("document-json")).to_contain_text("9007199254740993")
    assert page.url == entry and not deletes

    # Another V2 tab has an unsaved edit. Its workspace is covered after
    # sign-out, with draft recovery limited to its original verified identity.
    other = context.new_page()
    other.goto(global_entry)
    other.evaluate("""() => {
      const nativeFetch = window.fetch;
      window.fetch = async (path, options) => {
        const response = await nativeFetch(path, options);
        if (!response.url.endsWith('/_find')) return response;
        window.fetch = nativeFetch;
        const text = await response.text();
        window.heldRead = options.signal;
        await new Promise(resolve => {window.releaseRead = resolve});
        return new Response(text);
      };
    }""")
    other.locator("#explain summary").click()
    other.locator("#query").fill('{"selector":{},"limit":1}')
    other.locator("#run-query").click()
    other.wait_for_function("Boolean(window.releaseRead)")
    edit = other.locator("#edit-document")
    edit.click()
    other.locator("#draft").fill('{"unsaved":"keep for copy"}')
    g("open-account").click()
    g("account-remove").press("Enter")
    expect(g("account-status")).to_contain_text("server verified a guest session")
    assert page.request.get(session).json()["userCtx"]["name"] is None
    expect(g("signin")).to_be_visible()
    assert page.url == entry and deletes == [session]
    expect(other.locator("#account-page")).to_be_visible()
    expect(other.locator("#document-json")).to_have_count(0)
    assert other.evaluate("window.heldRead.aborted")
    other.evaluate("window.releaseRead()")
    expect(other.locator("#find-results")).to_be_empty()
    other.locator("#account-check").click()
    expect(other.locator("#account-details")).to_contain_text("Original session not verified")
    expect(other.locator("#account-recovery textarea")).to_have_count(0)
    g("signin").get_by_label("Username").fill(member)
    g("signin").get_by_label("Password", exact=True).fill(os.environ["DOE_TEST_PASSWORD"])
    g("signin").get_by_role("button", name="Sign in", exact=True).click()
    expect(g("document-json")).to_contain_text("9007199254740993")
    assert page.url == entry
    other.locator("#account-check").click()
    recovered = other.locator("#account-recovery").get_by_label("Document fields (JSON object)")
    expect(recovered).to_have_value('{"unsaved":"keep for copy"}')
    assert recovered.evaluate("e => e.readOnly")
    other.close()

    # A failed last identity check sends no DELETE.
    enter_account(global_entry)
    page.route(session, lambda r: r.fulfill(status=503, body=""), times=1)
    g("account-remove").click()
    expect(g("account-details")).to_contain_text("No cookie request was sent")
    expect(g("account-remove")).to_be_hidden()
    assert deletes == [session]

    g("account-return").click()
    expect(g("document-json")).to_contain_text("9007199254740993")

    # Switch real cookie after status renders; the immediately preceding GET
    # prevents deleting the other authorized user's session.
    enter_account(global_entry)
    login(page, admin)
    g("account-remove").click()
    expect(g("account-status")).to_contain_text("as " + admin)
    expect(g("account-remove")).to_be_hidden()
    assert deletes == [session]
    g("account-return").click()
    expect(g("identity")).to_contain_text(admin)
    g("open-account").click()
    expect(g("account-details")).to_contain_text("_admin")
    page.emulate_media(color_scheme="dark")
    page.set_viewport_size({"width": 360, "height": 740})
    g("account-remove").focus()
    expect(g("account-remove")).to_be_focused()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.screenshot(path=evidence / "account-mobile.png")

    # Native commit with its response replaced. When the following GET is
    # unavailable, status is unknown and Check only performs GET.
    def lost(route):
        if route.request.method == "DELETE":
            assert route.fetch(max_redirects=0).ok
            route.fulfill(status=502, body="")
            page.route(session, lambda r: r.fulfill(status=503, body=""), times=1)
        else:
            route.continue_()
    page.route(session, lost)
    g("account-remove").click()
    expect(g("account-status")).to_contain_text("outcome unknown")
    expect(g("account-remove")).to_be_hidden()
    page.unroute(session, lost)
    g("account-check").click()
    expect(g("account-status")).to_contain_text("guest session")
    assert deletes == [session, session]

    # Back to this entry also checks current state without replaying DELETE.
    page.goto(base + "/_utils/v2/")
    page.go_back()
    expect(g("account-status")).to_contain_text("guest session")
    assert page.url == global_entry and len(deletes) == 2
    print("Account history restored from BFCache:", page.evaluate("sessionStorage.getItem('test.account.bfcache')"))
    enter_account(entry)
    def reject(route):
        if route.request.method == "DELETE":
            route.fulfill(status=403, body="")
        else:
            route.continue_()
    page.route(session, reject)
    g("account-remove").click()
    expect(g("account-status")).to_contain_text("currently authenticates this session as " + member)
    expect(g("account-details")).to_contain_text("server rejected the cookie request")
    assert page.request.get(session).json()["userCtx"]["name"] == member
    expect(g("account-remove")).to_be_hidden()
    page.reload()
    expect(g("account-status")).to_contain_text(member)
    assert len(deletes) == 3
    context.close()

    # A browser supplying Basic on each request remains authenticated after the
    # native DELETE. Never serialize request headers or secrets to evidence.
    basic = base64.b64encode((admin + ":" + os.environ["DOE_ADMIN_PASSWORD"]).encode()).decode()
    context = browser.new_context(extra_http_headers={"Authorization": "Basic " + basic})
    page = context.new_page()
    page.goto(global_entry)
    expect(g("identity")).to_contain_text(admin)
    g("open-account").click()
    expect(g("account-details")).to_contain_text("HTTP Basic")
    g("account-remove").click()
    expect(g("account-status")).to_contain_text("currently authenticates this session as " + admin)
    expect(g("account-remove")).to_be_hidden()
    assert page.request.get(session).json()["userCtx"]["name"] == admin
    context.close()


def initial_read_interrupted(browser, hold_session):
    context = browser.new_context()
    page = context.new_page()
    login(page, admin)
    # Delay delivery of a native response. Control visibility so this check
    # does not depend on the window manager's active-tab policy.
    target = "/_session" if hold_session else "/_all_docs"
    page.add_init_script("""{
      const native = window.fetch;
      window.fetch = async (...args) => {
        const response = await native(...args);
        const url = new URL(response.url);
        if (sessionStorage.getItem('held-initial')) return response;
        if (!url.pathname.endsWith('TARGET') || url.searchParams.has('include_docs') !== INCLUDE) return response;
        sessionStorage.setItem('held-initial', 'yes');
        window.fetch = native;
        const wire = await response.text();
        await new Promise(resolve => window.releaseInitial = resolve);
        return new Response(wire);
      };
    }""".replace("TARGET", target).replace("INCLUDE", "false" if hold_session else "true"))
    reads = []
    page.on("request", lambda r: reads.append(r.url) if r.url.startswith(url + "/") else None)
    page.goto(global_entry)
    page.wait_for_function("typeof releaseInitial === 'function'")
    before = len(reads)
    if hold_session:
        assert before == 0
    else:
        assert before >= 1
    page.evaluate("""Object.defineProperty(document, 'hidden', {configurable:true, value:true});
        document.dispatchEvent(new Event('visibilitychange'))""")
    login(page, member)
    page.evaluate("async () => { releaseInitial(); await new Promise(resolve => setTimeout(resolve, 0)); }")
    assert page.locator("main").evaluate("e => e.inert") and len(reads) == before
    expect(page.locator("#document-json")).to_have_count(0)
    page.evaluate("""delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))""")
    expect(page.locator("#identity")).to_have_text("Signed in as " + member)
    expect(page.locator("#document-json")).to_contain_text("9007199254740993")
    assert len(reads) > before and page.url == global_entry
    context.close()


def restored_drafts(browser, location, switch):
    context = browser.new_context()
    context.add_init_script("""addEventListener('pageshow', e => {
      if(e.persisted) sessionStorage.setItem('drafts-restored','yes');
    })""")
    page = context.new_page()
    login(page, member)
    page.goto(location)
    expect(page.locator("#document-json")).to_be_visible()
    page.locator("#explain summary").click()
    query = '{"selector":{"typed":9007199254740993}}'
    key = '["typed  key"]'
    page.locator("#query").fill(query)
    page.locator("#views > summary").click()
    page.locator("#discover-views").click()
    page.locator("#view-key").fill(key)
    page.goto(base + "/_utils/v2/")
    if switch:
        login(page, admin)
    page.go_back(wait_until="commit")
    expect(page.locator("#account-page")).to_be_visible()
    assert page.evaluate("sessionStorage.getItem('drafts-restored')") == "yes"
    expect(page.locator("#document-json")).to_have_count(0)
    page.locator("#account-check").click()
    if switch:
        expect(page.locator("#account-details")).to_contain_text("Original session not verified")
        expect(page.locator("#account-recovery textarea")).to_have_count(0)
        login(page, member)
        page.locator("#account-check").click()
    copy = page.locator("#account-recovery textarea")
    expect(copy).to_have_count(2)
    assert copy.evaluate_all("items => items.map(e => e.readOnly && e.value)") == [query, key]
    assert page.url == location
    context.close()


def retired_write(browser, fixture, deleting):
    context = browser.new_context()
    page = context.new_page()
    login(page, member)
    target_id = "change:" + ("remove" if deleting else "edit")
    target = url + "/" + quote(target_id, safe="")
    original = fixture.put(target, data={"value": "original"}).json()["rev"]
    address = base + "/_utils/v2/?" + urlencode({"db": db, "doc": target_id}) + "#field=value"
    page.goto(address)
    page.locator("#edit-document").click()
    expect(page.locator("#document-editor")).to_be_visible()
    method = "DELETE" if deleting else "PUT"
    writes = []
    page.on("request", lambda r: writes.append(r.method) if r.method in ("DELETE", "PUT") else None)
    page.evaluate("""method => {
      const native = window.fetch;
      window.fetch = async (path, opts) => {
        const response = await native(path, opts);
        if (opts?.method !== method) return response;
        window.fetch = native;
        const wire = await response.text();
        await new Promise(resolve => window.deliverAck = resolve);
        return new Response(wire, {status:response.status});
      };
      const button = document.getElementById(method === 'DELETE' ? 'confirm-delete' : 'save-document');
      const submit = button.onclick;
      button.onclick = () => {window.submitted = submit()};
    }""", method)
    if deleting:
        page.locator("#delete-document").click()
        page.locator("#confirm-delete").click()
    else:
        page.locator("#draft").fill('{"value":"committed once"}')
        page.locator("#save-document").click()
    page.wait_for_function("typeof deliverAck === 'function'")
    if deleting:
        other = context.new_page()
        other.goto(base + "/_utils/v2/")
        other.locator("#open-account").click()
        other.locator("#account-remove").click()
        expect(other.locator("#account-status")).to_contain_text("verified a guest")
        expect(page.locator("#account-status")).to_contain_text("may have reached the server")
    else:
        # No V2 notification or tab switch: the completion itself verifies
        # the changed cookie before applying any success UI.
        login(page, admin)
        expect(page.locator("#document-editor")).to_be_visible()
    page.evaluate("async () => {deliverAck(); await submitted}")
    expect(page.locator("#account-status")).to_contain_text("may have reached the server")
    assert page.url == address and writes == [method]
    assert page.evaluate("!history.state?.deletedRevision")
    expect(page.locator("#account-recovery textarea")).to_have_count(0)
    current = fixture.get(target)
    if deleting:
        assert current.status == 404
    else:
        assert current.json()["value"] == "committed once" and current.json()["_rev"] != original
    context.close()


def silent_index_change(browser, fixture):
    context = browser.new_context()
    page = context.new_page()
    endpoint = url + "/_index"
    before = fixture.get(endpoint).json()
    login(page, member)
    page.goto(global_entry)
    page.locator("#indexes > summary").click()
    expect(page.locator("#index-list")).to_contain_text("_all_docs")
    page.locator("#index-body").fill('{"index":{"fields":["val"]},"name":"account-test"}')
    page.locator("#review-index").click()
    sent = []
    page.on("request", lambda r: sent.append(r.method) if r.url == endpoint else None)
    login(page, admin)
    assert not page.evaluate("document.hidden")
    page.locator("#create-index").click()
    expect(page.locator("#account-status")).to_contain_text("account changed")
    assert sent == [] and fixture.get(endpoint).json() == before
    assert page.evaluate("!Object.keys(sessionStorage).some(k => k.startsWith('doedb.v2.index:'))")

    # A separate authorized creation commits before its acknowledgement is
    # delivered. Only the submitting account gets a pending receipt.
    page.reload()
    page.locator("#indexes > summary").click()
    expect(page.locator("#index-list")).to_contain_text("_all_docs")
    page.locator("#index-body").fill('{"index":{"fields":["val"]},"name":"account-test"}')
    page.locator("#review-index").click()
    def switch_after_commit(route):
        if route.request.method == "GET":
            return route.continue_()
        result = route.fetch(max_redirects=0)
        assert result.ok and result.json()["result"] == "created"
        login(page, member)
        route.fulfill(response=result)
    page.route(endpoint, switch_after_commit)
    sent.clear()
    page.locator("#create-index").click()
    expect(page.locator("#account-status")).to_contain_text("account changed")
    assert sent == ["POST"]
    assert fixture.get(endpoint).json()["total_rows"] == before["total_rows"] + 1
    for user, pending in [(member, False), (admin, True)]:
        login(page, user)
        page.reload()
        page.locator("#indexes > summary").click()
        expect(page.locator("#index-list")).to_contain_text("account-test")
        if pending:
            expect(page.locator("#checked-indexes")).to_be_visible()
        else:
            expect(page.locator("#checked-indexes")).to_be_hidden()
    page.locator("#checked-indexes").click()
    expect(page.locator("#review-index")).to_be_visible()
    context.close()


def late_workspace_read(browser, scoped):
    context = browser.new_context()
    page = context.new_page()
    login(page, member)
    if scoped:
        page.goto(entry)
        expect(page.locator("#document-json")).to_be_visible()
        page.locator("#explain summary").click()
        page.locator("#query").fill('{"selector":{},"limit":1}')
    # Hold a successful native reply while the same-origin cookie changes,
    # without signaling V2 or changing page visibility.
    def delay(route):
        original = route.fetch(max_redirects=0)
        assert original.ok
        login(page, admin)
        route.fulfill(response=original)
    if scoped:
        page.route("**/_partition/**/_find", delay, times=1)
        page.locator("#run-query").click()
    else:
        page.route("**/_all_docs?*include_docs=true*", delay, times=1)
        page.goto(global_entry)
    expect(page.locator("#account-status")).to_contain_text("account changed")
    assert not page.evaluate("document.hidden")
    expect(page.locator("#document-json")).to_have_count(0)
    expect(page.locator("#find-results")).to_be_empty()
    expect(page.locator("#results")).to_be_empty()
    expect(page.locator("#identity")).to_be_hidden()
    context.close()


def generated_draft(browser):
    context = browser.new_context()
    page = context.new_page()
    login(page, member)
    page.goto(global_entry)
    page.locator("#new-document").click()
    page.locator("#draft").fill('{"discarded":true}')
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#close-editor").click()
    page.locator("#new-document").click()
    page.locator("#generate-id").click()
    generated = page.locator("#document-id").input_value()
    assert len(generated) == 32
    other = context.new_page()
    other.goto(base + "/_utils/v2/")
    other.locator("#open-account").click()
    other.locator("#account-remove").click()
    expect(page.locator("#account-status")).to_contain_text("workspace is closed")
    expect(page.locator("#account-recovery textarea")).to_have_count(0)
    login(page, member)
    page.locator("#account-check").click()
    recovered = page.locator("#account-recovery textarea")
    expect(recovered).to_have_count(1)
    expect(recovered).to_have_value(generated)
    context.close()


def history_after_logout(browser):
    # Playwright normally disables BFCache. Record whether Chromium actually
    # chose it; browsers may evict an entry at any time.
    context = browser.new_context()
    context.add_init_script("""addEventListener('pageshow', e => {
        if (e.persisted) sessionStorage.setItem('test.account.restored', 'yes');
    })""")
    page = context.new_page()
    login(page, member)
    page.goto(global_entry)
    expect(page.locator("#document-json")).to_be_visible()
    page.goto(base + "/_utils/v2/")
    expect(page.locator("#identity")).to_contain_text(member)
    assert page.request.delete(session).ok
    page.go_back(wait_until="commit")
    page.wait_for_function("""document.querySelector('#identity').textContent === 'Browsing as a guest' ||
        document.querySelector('#account-status').textContent.includes('guest session')""")
    assert page.url == global_entry
    expect(page.locator("#document-json")).to_have_count(0)
    print("Prior member page restored with BFCache enabled:", page.evaluate("sessionStorage.getItem('test.account.restored') === 'yes'"))
    context.close()


with sync_playwright() as runtime:
    f = runtime.request.new_context(http_credentials={"username": admin, "password": os.environ["DOE_ADMIN_PASSWORD"],
                                                      "origin": base, "send": "always"})
    assert f.put(url + "?q=1&n=1&partitioned=true").ok
    try:
        assert f.put(url + "/_security", data={"members": {"names": [member]}}).ok
        target = url + "/" + quote(doc, safe="")
        rev = f.put(target, data={"val": 9007199254740993}).json()["rev"]
        assert f.put(url + "/_design/scope", data={"views": {"keys": {"map": "function(doc){emit(doc._id,null);}"}}}).ok
        with runtime.chromium.launch(executable_path=os.getenv("CHROMIUM")) as browser:
            silent_index_change(browser, f)
            for scoped in (False, True):
                late_workspace_read(browser, scoped)
            generated_draft(browser)
            exercise(browser)
            for hold_session in (True, False):
                initial_read_interrupted(browser, hold_session)
            for deleting in (False, True):
                retired_write(browser, f, deleting)
        with runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"), ignore_default_args=["--disable-back-forward-cache"]) as browser:
            history_after_logout(browser)
            for location in (global_entry, entry):
                for switch in (False, True):
                    restored_drafts(browser, location, switch)
            print("Verified four actual BFCache draft restorations across global and partition routes")
        assert f.get(target).json()["_rev"] == rev
    finally:
        assert f.delete(url).ok
        f.dispose()
print("PASS cookie and Basic account status, confirmation, changed caller, uncertain logout, draft recovery and exact return")
