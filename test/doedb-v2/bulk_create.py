"""Explicit create-only native batches against a disposable loopback release."""
import json
import os
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import quote, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from fixtures import grant_document_reader
from remove_view import login


def exercise(rt, stack, base):
    api = rt.request.new_context()
    stack.callback(api.dispose)
    login(api, base, "DOE_ADMIN")
    db = "batch-" + uuid4().hex
    root = base + "/" + db
    entry = base + "/_utils/v2/?db=" + db
    bulk = root + "/_bulk_docs"
    keys = root + "/_all_docs"
    assert api.put(root + "?q=2&n=1").status == 201
    stack.callback(api.delete, root)
    assert api.put(root + "/_security", data={"members": {"names": [os.environ["DOE_TEST_USER"]]}}).ok
    assert api.put(root + "/_design/application", data={"language": "javascript",
        "validate_doc_update": "function(n){if(n._id==='blocked')throw({forbidden:'fixture-private-reason'});}"}).ok
    original = api.put(root + "/live", data={"keep": True}).json()["rev"]
    first = api.put(root + "/returned", data={"earlier": True}).json()["rev"]
    assert api.delete(root + "/returned?rev=" + first).ok
    browser = rt.chromium.launch(executable_path=os.getenv("CHROMIUM"), ignore_default_args=["--disable-back-forward-cache"])
    stack.callback(browser.close)
    p = browser.new_page(viewport={"width": 1120, "height": 820})
    p.add_init_script("addEventListener('pageshow', e=>{if(e.persisted)sessionStorage.setItem('batch-restored','yes')})")
    login(p.request, base, "DOE_TEST")
    account = os.environ["DOE_TEST_USER"]
    writes = []
    reads = []
    p.on("request", lambda r: writes.append(r.post_data) if r.method == "POST" and r.url == bulk else
         reads.append(r.post_data) if r.method == "POST" and r.url == keys else None)
    panel = p.locator("#bulk-create")
    g = lambda k: p.locator("#bulk-" + k)
    def expand():
        summary = panel.locator("summary")
        expect(summary).to_be_visible()
        summary.focus()
        expect(summary).to_be_focused()
        summary.press("Enter")
        expect(panel).to_have_attribute("open", "")
    def open_panel(route=entry):
        p.goto(route)
        expand()
    def review(text):
        g("input").fill(text)
        g("review").press("Enter")
        expect(g("decision")).to_be_visible()
        expect(g("submit")).to_be_enabled()
    def pending():
        expect(g("observe")).to_be_visible()
        expect(g("observe")).to_be_enabled()
        return p.evaluate("k=>sessionStorage.getItem(k)", receipt)
    receipt = "doedb-v2:bulk-create:" + json.dumps([account, db], separators=(",", ":"))
    named = "snow/雪 #?%"
    raw = '[ {"_id":"live","keep":false},\n{"_id":' + json.dumps(named, ensure_ascii=False) + \
          ',"wide":9007199254740993,"nested":{"n":1.2300e+9,"n":-9007199254740993}},' + \
          '{"_id":"blocked"},{"_id":"returned","back":true} ]'
    open_panel()
    for invalid in ['[]', '{"docs":[]}', '[{"_id":"a","\\u005fid":"b"}]', '[{"_id":"a"},{"_id":"a"}]',
                    '[{"_id":"_design/x"}]', '[{"_id":"org.couchdb.user:x"}]', '[{"_id":"a","_rev":"1-a"}]',
                    '[{"_id":"a","_attachments":{}}]', '[{"_id":"a","_deleted":true}]',
                    '[{"_id":"a","new_edits":false}]', json.dumps([{"_id": str(i)} for i in range(11)]),
                    json.dumps([{"_id": "a", "padding": "x"*262144}])]:
        g("input").fill(invalid)
        g("review").click()
        expect(g("status")).to_contain_text("Enter 1–10")
        expect(g("decision")).to_be_hidden()
    review(raw)
    g("back").press("Enter")
    expect(g("input")).to_be_focused()
    assert g("input").input_value() == raw and not writes
    review(raw)
    g("input").fill('[{"_id":"changed"}]')
    expect(g("decision")).to_be_hidden()
    review(raw)
    assert g("rows").locator("code").all_text_contents() == ["live", named, "blocked", "returned"]
    shots = Path(os.environ["DOE_SCREENSHOTS"])
    shots.mkdir(exist_ok=True, parents=True)
    panel.screenshot(path=shots / "batch-light.png")
    assert not writes
    g("submit").press("Enter")
    expect(g("status")).to_contain_text("Server outcomes")
    outcomes = g("rows").locator("li").all_text_contents()
    assert "Conflict" in outcomes[0] and "Created · 1-" in outcomes[1] and "forbidden" in outcomes[2] and "Created · 3-" in outcomes[3]
    assert writes == ['{"docs":' + raw + '}'] and not reads
    assert api.get(root + "/live").json() == {"_id": "live", "_rev": original, "keep": True}
    assert api.get(root + "/blocked").status == 404
    assert api.get(root + "/" + quote(named, safe="")).json()["wide"] == 9007199254740993
    assert "fixture-private-reason" not in panel.text_content()
    p.set_viewport_size({"width": 360, "height": 800})
    p.emulate_media(color_scheme="dark")
    assert p.evaluate("document.documentElement.scrollWidth === innerWidth")
    panel.screenshot(path=shots / "batch-dark.png")

    # The native batch commits one row before the simulated reply is lost or malformed.
    for index, variant in enumerate(["gateway", "duplicate-id", "missing", "ambiguous-field"]):
        new_id = "uncertain-" + str(index)
        text = json.dumps([{"_id": new_id, "note": "draft-only-marker"}, {"_id": "blocked"}])
        review(text)
        def substitute(route):
            native = route.fetch(max_redirects=0, max_retries=0)
            data = native.json()
            assert native.status == 201 and data[0]["ok"] and data[1]["error"] == "forbidden"
            if variant == "gateway":
                route.fulfill(status=502)
            elif variant == "duplicate-id":
                route.fulfill(json=[data[0], data[0]], status=201)
            elif variant == "missing":
                route.fulfill(json=data[:1], status=201)
            else:
                body = native.text().replace('"ok":true', '"ok":false,"ok":true')
                assert body != native.text()
                route.fulfill(status=201, content_type="application/json", body=body)
        p.route(bulk, substitute, times=1)
        g("submit").press("Enter")
        assert json.loads(pending()) == [new_id, "blocked"]
        assert api.get(root + "/" + new_id).json()["note"] == "draft-only-marker"
        assert len(writes) == index + 2 and "draft-only-marker" not in p.evaluate("JSON.stringify(sessionStorage)")
        if not index:
            # Navigating back must preserve uncertainty while clearing the prior review.
            p.goto(base + "/_up")
            p.go_back(wait_until="commit")
            p.wait_for_function("sessionStorage.getItem('batch-restored')==='yes'")
            expect(p.locator("#account-status")).to_contain_text("previous workspace is closed")
            p.locator("#account-check").click()
            expect(p.locator("#account-recovery textarea")).to_have_value(text)
            p.once("dialog", lambda dialog: dialog.accept())
            with p.expect_navigation(wait_until="domcontentloaded"):
                p.locator("#account-return").click()
            expand()
            assert json.loads(pending()) == [new_id, "blocked"]
            p.route(keys, lambda r: r.fulfill(json={"rows": []}), times=1)
            g("observe").click()
            expect(g("status")).to_contain_text("Could not verify")
            expect(g("ack")).to_be_hidden()
        if index == 2:
            saved_rev = api.get(root + "/" + new_id).json()["_rev"]
            assert api.delete(root + "/" + new_id + "?rev=" + saved_rev).ok
        g("observe").click()
        expect(g("status")).to_contain_text("Current observations only")
        assert json.loads(reads[-1]) == {"keys": [new_id, "blocked"]}
        expect(g("rows")).to_contain_text("Deleted" if index == 2 else "Live")
        expect(g("rows")).to_contain_text("No row reported")
        g("ack").click()
        expect(g("status")).to_contain_text("Receipt acknowledged")
        assert p.evaluate("k=>sessionStorage.getItem(k)", receipt) is None
        assert len(writes) == index + 2

    review('[{"_id":"never-sent"}]')
    login(p.request, base, "DOE_ADMIN")
    g("submit").press("Enter")
    expect(p.locator("#account-status")).to_contain_text("account changed")
    assert api.get(root + "/never-sent").status == 404 and len(writes) == 5
    open_panel()
    review('[{"_id":"role-test"}]')
    report = p.request.get(base + "/_session").json()
    report["userCtx"]["roles"].append("extra-fixture")
    p.route(base + "/_session", lambda r: r.fulfill(json=report), times=1)
    g("submit").press("Enter")
    expect(p.locator("#account-status")).to_contain_text("roles changed")
    assert len(writes) == 5
    open_panel()
    review('[{"_id":"by-admin"}]')
    g("submit").press("Enter")
    expect(g("rows")).to_contain_text("Created · 1-")
    assert api.get(root + "/by-admin").ok
    # The POST really commits; only the original caller may reconcile its receipt.
    review('[{"_id":"late-admin"}]')
    def switch(route):
        native = route.fetch(max_redirects=0, max_retries=0)
        assert native.status == 201
        login(p.request, base, "DOE_TEST")
        route.fulfill(response=native)
    p.route(bulk, switch, times=1)
    g("submit").press("Enter")
    expect(p.locator("#account-status")).to_contain_text("account changed")
    assert api.get(root + "/late-admin").ok and len(writes) == 7
    open_panel()
    expect(g("observe")).to_be_hidden()
    expect(g("rows")).to_be_empty()
    login(p.request, base, "DOE_ADMIN")
    open_panel()
    g("observe").click()
    expect(g("rows")).to_contain_text("late-admin · Live")
    g("ack").click()
    expect(g("status")).to_contain_text("Receipt acknowledged")
    assert len(writes) == 7

    # Global workspace uses ordinary native partitioned IDs. The scoped route has no bulk control.
    pdb = db + "-parts"
    pbase = base + "/" + pdb
    assert api.put(pbase + "?q=2&n=1&partitioned=true").status == 201
    stack.callback(api.delete, pbase)
    open_panel(base + "/_utils/v2/?db=" + pdb)
    review('[{"_id":"north:one"},{"_id":"south:two"}]')
    g("submit").click()
    expect(g("status")).to_contain_text("Server outcomes")
    assert api.get(pbase + "/north:one").ok and api.get(pbase + "/south:two").ok
    p.goto(base + "/_utils/v2/?db=" + pdb + "&partition=north")
    expect(p.locator("#results")).to_contain_text("north:one")
    expect(panel).to_be_hidden()

    # This identity was never a member/writer in the separate reader-only database.
    single = db + "-reader"
    small = base + "/" + single
    assert api.put(small + "?q=1&n=1").status == 201
    stack.callback(api.delete, small)
    assert api.put(small + "/_security", data={"members": {"names": ["fixture-other"]}}).ok
    grant = grant_document_reader(api, base, single, account)
    stack.callback(api.delete, grant, headers={"X-Couch-Persist": "false"})
    login(p.request, base, "DOE_TEST")
    open_panel(base + "/_utils/v2/?db=" + single)
    reader_writes = []
    p.on("request",lambda r: reader_writes.append(r.url) if r.url == small + "/_bulk_docs" else None)
    g("input").fill('[{"_id":"denied"}]')
    g("review").click()
    expect(g("status")).to_contain_text("unconfirmed")
    expect(g("submit")).to_be_hidden()
    assert not reader_writes
    assert p.request.post(small + "/_bulk_docs", data={"docs": [{"_id": "denied"}]}).status == 403
    assert api.get(small + "/denied").status == 404
    p.close()
    print("PASS q2 member/admin, exact array wire, live conflict, validator denial, tombstone reuse; four committed partial batches with uncertain replies and keyed reconciliation; BFCache, held account change, role preflight, separate q1 reader refusal, desktop/dark 360 and keyboard.")


if __name__ == "__main__":
    url = os.environ["DOE_TEST_URL"].rstrip("/")
    if urlsplit(url).hostname not in ("127.0.0.1", "::1"):
        raise ValueError("Use only the disposable loopback release.")
    with sync_playwright() as runtime, ExitStack() as resources:
        exercise(runtime, resources, url)
