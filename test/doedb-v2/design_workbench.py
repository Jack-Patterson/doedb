"""Read-only design revision inspection using disposable native authorization."""
import json
import os
import secrets
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from fixtures import grant_document_reader


def exercise(pw, base, stack):
    admin = pw.request.new_context(max_redirects=0)
    stack.callback(admin.dispose)

    def login(client, name, password):
        assert client.post(base + "/_session", data={"name": name, "password": password}).ok
        assert client.get(base + "/_session").json()["userCtx"]["name"] == name

    login(admin, os.environ["DOE_ADMIN_USER"], os.environ["DOE_ADMIN_PASSWORD"])
    token = uuid4().hex
    member, password = os.environ["DOE_TEST_USER"], os.environ["DOE_TEST_PASSWORD"]
    manager, secret = "manager-" + token, secrets.token_urlsafe(24)
    user = base + "/_users/org.couchdb.user:" + manager
    made = admin.put(user, data={"type": "user", "name": manager, "password": secret, "roles": []})
    assert made.ok
    stack.callback(admin.delete, user + "?rev=" + made.json()["rev"])
    name = "designs-" + token
    db = base + "/" + name
    assert admin.put(db + "?q=2&n=1&partitioned=true").ok
    stack.callback(admin.delete, db)
    assert admin.put(db + "/_security", data={"admins": {"names": [manager]}, "members": {"names": [member]}}).ok
    special = "02-read ?#% 雪/leaf"
    path = db + "/_design/" + quote(special, safe="")
    identity = "_design/" + special
    code = "function(doc) {\n  emit(doc.score, 1);\n}"
    body = {"language": "javascript", "views": {"score": {"map": code, "reduce": "_sum"},
            "lib": {"helpers": "exports.unit = 1;"}}, "options": {"partitioned": True},
            "updates": {"noop": "function(doc, req) { return [null, 'ok']; }"},
            "shows": {"one": "function(doc, req) { return 'one'; }"},
            "lists": {"many": "function(head, req) { return 'many'; }"},
            "rewrites": [{"from": "all", "to": "_view/score"}],
            "custom": {"wide": 9007199254740993, "literal": "<fixture-tag>"}}
    assert admin.put(path, data=body).ok
    att = path + "/sample.bin"
    created = admin.put(att + "?rev=" + admin.get(path).json()["_rev"], data=b"synthetic design bytes",
                        headers={"Content-Type": "application/octet-stream"})
    assert created.ok
    revision = created.json()["rev"]
    assert admin.put(db + "/_design/00-filter", data={"filters": {"yes": "function(d,r) { return true; }"}}).ok
    assert admin.put(db + "/_design/01-validator", data={"validate_doc_update": "function(n,o,u,s) { return; }"}).ok
    assert admin.post(db + "/_index", data={"ddoc": "03-mango", "name": "score", "index": {"fields": ["score"]}}).ok
    assert admin.put(db + "/_design/04-other", data={"language": "fixture-language", "custom": [1, 2]}).ok
    fillers = [{"_id": "_design/z%02d" % i, "custom": i} for i in range(17)]
    assert all("rev" in r for r in admin.post(db + "/_bulk_docs", data={"docs": fillers}).json())

    browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM"), ignore_default_args=["--disable-back-forward-cache"])
    stack.callback(browser.close)
    page = browser.new_page(viewport={"width": 1160, "height": 820})
    page.add_init_script("addEventListener('pageshow', e => {if (e.persisted) sessionStorage.setItem('fixture.design.restored', 'yes');})")
    login(page.request, member, password)
    entry = base + "/_utils/v2/?db=" + name
    traffic = []
    page.on("request", lambda r: traffic.append((r.method, r.url)))
    panel = page.locator("#designs")
    el = lambda key: page.locator("#design-" + key)

    def opened():
        page.goto(entry)
        panel.locator(":scope > summary").press("Enter")

    def listed(next_page=False):
        with page.expect_response(lambda r: urlsplit(r.url).path.endswith("/_design_docs")) as got:
            el("next" if next_page else "list").press("Enter")
        report = got.value.json()
        params = parse_qs(urlsplit(got.value.url).query)
        assert params["limit"] == ["21"] and "include_docs" not in params
        assert all("doc" not in row for row in report["rows"])
        expect(el("choice").locator("option")).to_have_count(min(20, len(report["rows"])))
        return report["rows"]

    def select(rows, ident):
        match = next(row for row in rows if row["id"] == ident)
        rev = match["value"]["rev"]
        el("choice").select_option(label=ident + " · " + rev)
        return rev

    def loaded(ident, rev, button=None):
        with page.expect_response(lambda r: "/_design/" in r.url and "rev=" in r.url) as got:
            (button or el("read")).press("Enter")
        native = got.value
        assert native.ok and parse_qs(urlsplit(native.url).query)["rev"] == [rev]
        expect(el("title")).to_have_text(ident)
        assert el("raw").text_content() == native.text()
        assert native.json()["_id"] == ident and native.json()["_rev"] == rev
        return native

    opened()
    assert not any("/_design" in url for _, url in traffic)
    first = listed()
    assert len(first) == 21
    second = listed(True)
    assert len(second) == 2 and second[0]["id"] == first[-1]["id"]
    expect(el("next")).to_be_hidden()
    first = listed()
    for ident, field in [("_design/00-filter", "filters"), ("_design/01-validator", "validate_doc_update"),
                         ("_design/03-mango", "language"), ("_design/04-other", "language")]:
        loaded(ident, select(first, ident))
        el("field").select_option(label=field)
        if field == "language":
            expect(el("definition")).to_contain_text("query" if ident.endswith("mango") else "fixture-language")
    assert select(first, identity) == revision
    # A subsequent native update cannot substitute its body for the selected revision.
    current = admin.get(path).json()
    assert admin.put(path, data={**current, "later": True}).ok
    native = loaded(identity, revision)
    assert "later" not in native.json() and native.json()["_attachments"]["sample.bin"]["stub"]
    assert '"wide":9007199254740993' in native.text()
    before = len(traffic)
    for field in ["_attachments", "custom", "lists", "shows", "updates", "options", "rewrites", "views"]:
        el("field").select_option(label=field)
        if field == "custom":
            el("member").select_option(label="wide")
            expect(el("definition").locator("pre")).to_have_text("9007199254740993")
        if field == "views":
            el("member").select_option(label="lib")
            expect(el("definition")).to_contain_text("exports.unit")
            el("member").select_option(label="score")
    assert el("definition").locator("pre").first.text_content() == code
    assert not page.locator("fixture-tag").count() and len(traffic) == before
    assert not any("sample.bin" in url for _, url in traffic)

    shots = Path(os.environ["DOE_SCREENSHOTS"])
    shots.mkdir(parents=True, exist_ok=True)
    for label, width, mode in [("desktop", 1160, "light"), ("mobile", 360, "dark")]:
        page.set_viewport_size({"width": width, "height": 820})
        page.emulate_media(color_scheme=mode)
        el("body").scroll_into_view_if_needed()
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        el("body").screenshot(path=shots / ("design-" + label + ".png"))

    # Use the existing named-view discovery and its own exact returned revision.
    page.locator("#views > summary").click()
    page.locator("#discover-views").click()
    page.locator("#named-view").select_option(label=identity + " · score (partition required)")
    loaded(identity, admin.get(path).json()["_rev"], page.locator("#inspect-view-design"))
    assert not any(method != "GET" for method, url in traffic if url.startswith(db + "/"))

    first = listed()
    select(first, identity)
    def controlled(wire):
        page.route("**/_design/**?rev=*", lambda rt: rt.fulfill(content_type="application/json", body=wire), times=1)
        el("read").click()
        expect(el("body")).to_be_hidden()
        expect(el("raw")).to_be_empty()
    controlled('{"_id":"_design/wrong","_rev":"1-other","private-marker":1}')
    expect(el("status")).to_contain_text("Could not verify")
    assert "private-marker" not in panel.inner_text()
    select(listed(), identity)
    controlled(json.dumps({"_id": identity, "_rev": "1-different", "private-marker": 1}))
    expect(el("status")).to_contain_text("Could not verify")
    select(listed(), identity)
    controlled(" " * (256 * 1024 + 1))
    expect(el("status")).to_contain_text("256 KiB")
    select(listed(), identity)
    page.route("**/_design/**?rev=*", lambda r: r.fulfill(status=404, body="private-marker"), times=1)
    el("read").click()
    expect(el("status")).to_contain_text("revision is unavailable")
    expect(el("raw")).to_be_empty()
    rows_with_body = [{"id": identity, "key": identity, "value": {"rev": revision}, "doc": {"private-marker": 1}}]
    page.route("**/_design_docs?*", lambda r: r.fulfill(json={"rows": rows_with_body}), times=1)
    el("list").click()
    expect(el("status")).to_contain_text("Could not verify")
    expect(el("choices")).to_be_hidden()
    select(listed(), identity)
    held = []
    def hold(route):
        actual = route.fetch(max_redirects=0)
        assert actual.ok
        held.append((route, actual))
        page.evaluate("window.designHeld = true")
    page.route("**/_design/**?rev=*", hold, times=1)
    el("read").click()
    page.wait_for_function("window.designHeld")
    panel.locator(":scope > summary").click()
    held[0][0].fulfill(response=held[0][1])
    panel.locator(":scope > summary").click()
    expect(el("raw")).to_be_empty()
    expect(el("choices")).to_be_hidden()

    select(listed(), identity)
    loaded(identity, admin.get(path).json()["_rev"])
    page.goto(base + "/_up")
    login(page.request, manager, secret)
    page.go_back(wait_until="commit")
    page.wait_for_function("sessionStorage.getItem('fixture.design.restored') === 'yes'")
    expect(el("raw")).to_be_empty()
    expect(el("choice").locator("option")).to_have_count(0)

    # The named database administrator can inspect the design on a fresh load.
    opened()
    loaded(identity, select(listed(), identity))
    # After an authorized response, a controlled session check reports a new role.
    session = page.request.get(base + "/_session").json()
    session["userCtx"]["roles"].append("fixture-extra-role")
    def changed(route):
        allowed = route.fetch(max_redirects=0)
        assert allowed.ok
        page.route(base + "/_session", lambda s: s.fulfill(json=session), times=1)
        route.fulfill(response=allowed)
    page.route("**/_design/**?rev=*", changed, times=1)
    el("read").click()
    expect(page.locator("#account-status")).to_contain_text("previous workspace is closed")
    expect(el("raw")).to_be_empty()
    # Explain checks the same role snapshot before publishing the plan.
    page.goto(entry)
    page.locator("#explain > summary").click()
    page.locator("#query").fill('{"selector":{},"limit":1}')
    page.route(db + "/_explain", changed, times=1)
    page.locator("#plan").click()
    expect(page.locator("#account-status")).to_contain_text("previous workspace is closed")
    expect(page.locator("#plan-results")).to_be_empty()

    page.goto(entry + "&partition=west")
    page.locator("#views > summary").click()
    expect(panel).to_be_hidden()
    expect(page.get_by_role("link", name="Inspect designs in the database workspace")).to_have_attribute("href", "?db=" + name)

    # A separate DB has only a standalone reader grant for this member.
    restricted = name + "-read"
    other = base + "/" + restricted
    assert admin.put(other + "?q=1&n=1").ok
    stack.callback(admin.delete, other)
    assert admin.put(other + "/_security", data={"members": {"names": ["other-fixture"]}}).ok
    grant = grant_document_reader(admin, base, restricted, member)
    stack.callback(admin.delete, grant, headers={"X-Couch-Persist": "false"})
    login(page.request, member, password)
    page.goto(base + "/_utils/v2/?db=" + restricted)
    panel.locator(":scope > summary").click()
    with page.expect_response(lambda r: "/_design_docs?" in r.url) as denied:
        el("list").click()
    assert denied.value.status == 403
    expect(el("status")).to_contain_text("HTTP 403")
    expect(el("choices")).to_be_hidden()
    guest = browser.new_page()
    guest.goto(entry)
    expect(guest.locator("#signin")).to_be_visible()
    expect(guest.locator("#designs")).to_be_hidden()
    guest.close()
    print("PASS native member and database administrator, 22 designs across two pages, historical exact body, stub only, mixed fields, scoped denial, Explain/design role checks and actual BFCache.")


if __name__ == "__main__":
    origin = os.environ["DOE_TEST_URL"].rstrip("/")
    if urlsplit(origin).hostname not in ("127.0.0.1", "::1"):
        raise ValueError("Use a disposable loopback listener.")
    with sync_playwright() as runtime, ExitStack() as cleanup:
        exercise(runtime, origin, cleanup)
