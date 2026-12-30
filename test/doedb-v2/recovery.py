"""Recover application fields into a draft on a disposable, authenticated fork release."""
import base64
import json
import os
import time
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from fixtures import grant_document_reader
from remove_view import login


def exercise(runtime, stack, base):
    admin = runtime.request.new_context(max_redirects=0)
    stack.callback(admin.dispose)
    login(admin, base, "DOE_ADMIN")
    db = "recover-" + uuid4().hex
    root = base + "/" + db
    doc = "snow/雪 #%"
    url = root + "/" + quote(doc, safe="")
    assert admin.put(root + "?q=2&n=1").status == 201
    stack.callback(admin.delete, root)
    assert admin.get(root).json()["cluster"]["q"] == 2
    assert admin.put(root + "/_security", data={"members": {"names": [os.environ["DOE_TEST_USER"]]}}).ok
    before, after = b"old\x00", b"current\xff\x00"
    def attached(raw):
        return {"file.bin": {"content_type": "application/octet-stream", "data": base64.b64encode(raw).decode()}}
    original = {"old": {"a/#": [9007199254740993, -9007199254740993]}, "_attachments": attached(before)}
    old = admin.put(url, data=original).json()["rev"]
    def update():
        curr = admin.get(url).json()
        return admin.put(url, data={"_rev": curr["_rev"], "currentOnly": True, "_attachments": attached(after)}).json()["rev"]
    current = update()
    assert admin.get(url + "/file.bin?rev=" + old).body() == before
    assert admin.get(url + "/file.bin?rev=" + current).body() == after

    browser = runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"), ignore_default_args=["--disable-back-forward-cache"])
    stack.callback(browser.close)
    page = browser.new_page(viewport={"width": 1120, "height": 820})
    page.add_init_script("addEventListener('pageshow',e=>{if(e.persisted)sessionStorage.setItem('history-restored','yes')})")
    login(page.request, base, "DOE_TEST")
    entry = base + "/_utils/v2/?" + urlencode({"db": db, "doc": doc})
    cap = base + "/_doedb_capabilities/" + db + "?" + urlencode({"doc_id": doc})
    history = url + "?conflicts=true&deleted_conflicts=true&revs_info=true"
    requests = []
    page.on("request", lambda r: requests.append((r.method, r.url)))
    writes = lambda: [(m, p) for m, p in requests if m in ("PUT", "POST", "DELETE", "COPY") and p.startswith(root + "/")]
    g = lambda k: page.locator("#rev-" + k)
    panel = page.locator("#revisions")
    draft = page.locator("#draft")
    def compare(rev=old):
        g("right").select_option(rev)
        g("compare").press("Enter")
        expect(g("right-title")).to_contain_text(rev)
    def open_doc(path=entry, rev=old, admitted=True):
        page.goto(path)
        expect(page.locator("#edit-hint")).to_contain_text("advertises" if admitted else "cannot submit")
        panel.locator("summary").first.press("Enter")
        compare(rev)
    def load():
        g("load").press("Enter")
        expect(draft).to_be_focused()
    def discard():
        page.once("dialog", lambda event: event.accept())
        page.locator("#close-editor").press("Enter")
        expect(draft).to_be_hidden()

    open_doc()
    g("preview").press("Enter")
    assert json.loads(g("fields").text_content()) == {"old": original["old"]}
    shots = Path(os.environ["DOE_SCREENSHOTS"])
    shots.mkdir(exist_ok=True, parents=True)
    g("recovery").screenshot(path=shots / "recovery-light.png")
    page.set_viewport_size({"width": 360, "height": 800})
    page.emulate_media(color_scheme="dark")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    load()
    assert json.loads(draft.input_value()) == {"old": original["old"]}
    expect(page.locator("#editor-context")).to_contain_text(current)
    expect(page.locator("#metadata-note")).to_contain_text(old)
    page.locator("#document-editor").screenshot(path=shots / "recovery-dark.png")
    assert not writes()
    discard()
    assert not writes() and admin.get(url).json()["_rev"] == current

    open_doc()
    # A held recovery cannot overwrite a draft opened independently during its read.
    def hold(route):
        res = route.fetch(max_redirects=0)
        assert res.status == 200
        held.append((route, res))
    held = []
    def wait_held():
        deadline = time.monotonic() + 10
        while not held:
            assert time.monotonic() < deadline
            page.wait_for_timeout(20)
    page.route(history, hold, times=1)
    g("load").click()
    wait_held()
    page.locator("#edit-document").click()
    draft.fill('{"myDraft":true}')
    assert held
    route, res = held.pop()
    route.fulfill(response=res)
    expect(g("status")).to_contain_text("Close the existing draft")
    assert draft.input_value() == '{"myDraft":true}' and not writes()
    discard()

    open_doc()
    fresh = update()
    g("load").click()
    expect(g("status")).to_contain_text("winning revision changed")
    expect(draft).to_be_hidden()
    open_doc()
    load()
    changed = update()
    with page.expect_response(lambda r: r.request.method == "PUT" and r.url.startswith(url + "?rev=" + fresh)) as stale:
        page.locator("#save-document").press("Enter")
    assert stale.value.status == 409 and admin.get(url).json()["_rev"] == changed
    expect(draft).to_have_value('{"old":{"a/#":[9007199254740993,-9007199254740993]}}')
    discard()
    open_doc()
    load()
    assert len(writes()) == 1
    stubs = admin.get(url).json()["_attachments"]
    with page.expect_response(lambda r: r.request.method == "PUT" and r.url.startswith(url + "?rev=" + changed)) as saved:
        page.locator("#save-document").press("Enter")
    assert saved.value.status == 201
    now = admin.get(url).json()
    assert now["_attachments"] == stubs
    assert now["old"] == original["old"] and "currentOnly" not in now
    assert int(now["_rev"].split("-")[0]) == int(changed.split("-")[0]) + 1
    assert admin.get(url + "/file.bin").body() == after and len(writes()) == 2
    assert not any("/file.bin" in p for _, p in requests)

    login(page.request, base, "DOE_ADMIN")
    open_doc()
    load()
    assert json.loads(draft.input_value()) == {"old": original["old"]}
    discard()
    assert len(writes()) == 2
    open_doc()
    page.route(cap, lambda r: r.fulfill(json={"version": 1, "operations": []}), times=1)
    g("load").click()
    expect(g("status")).to_contain_text("has not confirmed editing")
    expect(draft).to_be_hidden()
    open_doc()
    partial = admin.get(history).json()
    del partial["_attachments"]
    page.route(history, lambda r: r.fulfill(json=partial), times=1)
    g("load").click()
    expect(g("status")).to_contain_text("metadata changed")
    expect(draft).to_be_hidden()
    open_doc()
    route_url = url + "?rev=" + old
    page.route(route_url, lambda r: r.fulfill(json={"_id": doc, "_rev": old, "_deleted": True}), times=1)
    g("load").click()
    expect(g("status")).to_contain_text("source body changed")
    open_doc()
    page.route(route_url, lambda r: r.fulfill(status=404), times=1)
    g("load").click()
    expect(g("status")).to_contain_text("HTTP 404")
    open_doc()
    page.route(history, hold, times=1)
    g("load").click()
    wait_held()
    panel.locator("summary").first.press("Enter")
    assert held
    route, res = held.pop()
    route.fulfill(response=res)
    expect(draft).to_be_hidden()
    open_doc()
    page.route(history, hold, times=1)
    g("load").click()
    page.wait_for_function("document.querySelector('#rev-status').textContent.includes('Checking')")
    # Wait for the intercepted native history GET before altering its final session report.
    wait_held()
    report = page.request.get(base + "/_session").json()
    report["userCtx"]["roles"].append("fixture-extra")
    page.route(base + "/_session", lambda r: r.fulfill(json=report), times=1)
    route, res = held.pop()
    route.fulfill(response=res)
    expect(page.locator("#account-status")).to_contain_text("roles changed")
    expect(g("fields")).to_be_empty()
    open_doc()
    page.route(history, hold, times=1)
    g("load").click()
    wait_held()
    login(page.request, base, "DOE_TEST")
    route, res = held.pop()
    route.fulfill(response=res)
    expect(page.locator("#account-status")).to_contain_text("account changed")
    expect(draft).to_be_hidden()
    open_doc()
    page.goto(base + "/_up")
    page.go_back(wait_until="commit")
    page.wait_for_function("sessionStorage.getItem('history-restored') === 'yes'")
    expect(g("fields")).to_be_empty()
    expect(draft).to_be_hidden()

    # A losing live leaf alongside an unchanged winner rules out every draft recovery.
    open_doc()
    leaf = {"_id": doc, "_rev": "2-branch", "_revisions": {"start": 2, "ids": ["branch", old.split("-")[1]]}}
    assert admin.post(root + "/_bulk_docs", data={"new_edits": False, "docs": [leaf]}).ok
    assert admin.get(history).json()["_conflicts"] == ["2-branch"]
    g("load").press("Enter")
    expect(g("status")).to_contain_text("Revision history changed")
    expect(draft).to_be_hidden()
    open_doc()
    expect(g("load")).to_be_hidden()
    compare("2-branch")
    expect(g("load")).to_be_hidden()
    assert len(writes()) == 2

    # A real tombstone on the winner's ancestry is readable but never editable as a recovery source.
    reincarnated = root + "/revived"
    seed = admin.put(reincarnated, data={"earlier": True}).json()["rev"]
    tomb = admin.delete(reincarnated + "?rev=" + seed).json()["rev"]
    assert admin.put(reincarnated, data={"back": True}).ok
    assert admin.get(reincarnated + "?rev=" + tomb).json()["_deleted"] is True
    revived_entry = base + "/_utils/v2/?" + urlencode({"db": db, "doc": "revived"})
    open_doc(revived_entry, tomb)
    expect(g("right-json")).to_contain_text('"_deleted":true')
    expect(g("load")).to_be_hidden()

    unsupported = root + "/metadata"
    first = admin.put(unsupported, data={"_access": {"key": "fixture"}, "earlier": True}).json()["rev"]
    assert admin.put(unsupported, data={"_rev": first, "current": True}).ok
    open_doc(base + "/_utils/v2/?" + urlencode({"db": db, "doc": "metadata"}), first)
    expect(g("right-json")).to_contain_text('"_access"')
    expect(g("load")).to_be_hidden()

    assert admin.post(root + "/_compact", data={}).ok
    deadline = time.monotonic() + 60
    while admin.get(reincarnated + "?rev=" + seed).status != 404:
        assert time.monotonic() < deadline
        time.sleep(.15)
    page.goto(revived_entry)
    panel.locator("summary").press("Enter")
    expect(g("right").locator('option[value="' + seed + '"]')).to_have_js_property("disabled", True)
    expect(g("load")).to_be_hidden()

    # This identity is an additional reader from the start on a different database.
    single = db + "-reader"
    small = base + "/" + single
    assert admin.put(small + "?q=1&n=1").status == 201
    stack.callback(admin.delete, small)
    assert admin.put(small + "/_security", data={"members": {"names": ["fixture-other"]}}).ok
    rev = admin.put(small + "/sample", data={"old": True}).json()["rev"]
    assert admin.put(small + "/sample", data={"_rev": rev, "new": True}).ok
    grant = grant_document_reader(admin, base, single, os.environ["DOE_TEST_USER"])
    stack.callback(admin.delete, grant, headers={"X-Couch-Persist": "false"})
    open_doc(base + "/_utils/v2/?" + urlencode({"db": single, "doc": "sample"}), rev, False)
    expect(g("load")).to_be_hidden()
    page.close()
    print("PASS q2 recovery draft, exact old application integers and current attachment bytes, explicit Save/409, dirty editor, held reads, BFCache, native new sibling, deleted ancestor, compacted ancestor, reserved metadata and q1 standalone reader. Swapped deleted/missing source replies and unavailable admission during insertion were controlled.")


if __name__ == "__main__":
    origin = os.environ["DOE_TEST_URL"].rstrip("/")
    if urlsplit(origin).hostname not in ("127.0.0.1", "::1"):
        raise ValueError("Use a disposable loopback fixture.")
    with sync_playwright() as runtime, ExitStack() as resources:
        exercise(runtime, resources, origin)
