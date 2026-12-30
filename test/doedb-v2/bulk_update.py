"""Reviewed native bulk replacements on a disposable loopback fork release."""
import json
import os
import re
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import quote, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from fixtures import grant_document_reader
from remove_view import login


def exercise(rt, cleanup, base):
    admin = rt.request.new_context(max_redirects=0)
    cleanup.callback(admin.dispose)
    login(admin, base, "DOE_ADMIN")
    member = os.environ["DOE_TEST_USER"]
    browser = rt.chromium.launch(executable_path=os.getenv("CHROMIUM"), ignore_default_args=["--disable-back-forward-cache"])
    cleanup.callback(browser.close)
    p = browser.new_page(viewport={"width": 1120, "height": 820})
    p.add_init_script("addEventListener('pageshow',e=>{if(e.persisted)sessionStorage.setItem('update-cache','yes')})")
    def database(shards, names):
        name = "replace-" + uuid4().hex
        dburl = base + "/" + name
        assert admin.put(dburl + f"?q={shards}&n=1").status == 201
        cleanup.callback(admin.delete, dburl)
        assert admin.get(dburl).json()["cluster"]["q"] == shards
        assert admin.put(dburl + "/_security", data={"members": {"names": names}}).ok
        return name, dburl
    db, root = database(2, [member])
    bulk = root + "/_bulk_docs"
    keys = root + "/_all_docs"
    def url(id):
        return root + "/" + quote(id, safe="")
    def save(id, doc):
        res = admin.put(url(id), data=doc)
        assert res.ok
        return res.json()["rev"]
    def seed(id):
        return save(id, {"before": "reviewed field"})
    assert admin.put(root + "/_design/rules", data={"validate_doc_update":
        "function(n,o){if(o && n.reject)throw({forbidden:'synthetic-private-reason'});}"}).ok
    id = "snow/雪 #%?"
    rev = seed(id)
    keep = seed("untouched")
    stale = seed("stale")
    refused = seed("reject")
    attached = save("attached", {"_attachments": {"f.bin": {"data": "AP8=", "content_type": "application/octet-stream"}}})
    branch = seed("branched")
    branch = save("branched", {"_rev": branch, "winner": True})
    single = seed("claim")
    removed = seed("tombstone")
    assert admin.delete(url("tombstone") + "?rev=" + removed).ok
    writes, requests = [], []
    def track(r):
        requests.append((r.method, r.url))
        if r.method == "POST" and r.url == bulk:
            writes.append(r.post_data)
    p.on("request", track)
    login(p.request, base, "DOE_TEST")
    panel = p.locator("#bulk-create")
    g = lambda key: p.locator("#bulk-" + key)
    def expand():
        summary = panel.locator("summary")
        expect(summary).to_be_visible()
        summary.focus()
        expect(summary).to_be_focused()
        summary.press("Enter")
        expect(panel).to_have_attribute("open", "")
    def enter(name=db):
        p.goto(base + "/_utils/v2/?db=" + name)
        expand()
        g("mode").select_option("replace")
    def draft(id, rev, **extra):
        return json.dumps([{"_id": id, "_rev": rev, **extra}], ensure_ascii=False)
    def inspect(text):
        g("input").fill(text)
        g("review").press("Enter")
    def review(text):
        inspect(text)
        expect(g("submit")).to_be_visible()
        expect(g("submit")).to_be_enabled()
        expect(g("warning")).to_contain_text("Fields omitted")
    def confirm():
        g("submit").press("Enter")
    enter()
    for bad in [draft(id, rev, _attachments={}), draft(id, rev, _deleted=False),
                draft(id, rev, new_edits=False), draft("_local/x", rev), draft("_design/x", rev),
                draft("org.couchdb.user:x", rev), '[{"_id":"x"}]',
                '[{"_id":"x","_rev":"1-a","\\u005frev":"1-b"}]',
                draft("x", "0-b"), draft("x", "7-"), draft("x", 2),
                json.dumps([{"_id": id, "_rev": rev}]*2)]:
        count = len(requests)
        inspect(bad)
        expect(g("status")).to_contain_text("Enter 1–10")
        expect(g("submit")).to_be_hidden()
        assert len([r for r in requests[count:] if r[1].startswith(root + "/")]) == 0
    for target, version in [("attached", attached), ("absent", rev), ("tombstone", removed), (id, "1-mismatch")]:
        inspect(draft(target, version))
        expect(g("status")).to_contain_text("Review unavailable")
        expect(g("submit")).to_be_hidden()
    assert not any(u.endswith("/f.bin") for _, u in requests)
    assert admin.get(url("attached") + "/f.bin").body() == b"\x00\xff"
    review(draft("branched", branch))
    assert admin.post(bulk, data={"new_edits": False, "docs": [{"_id":"branched", "_rev":"1-branch", "other":1}]}).ok
    winner = admin.get(url("branched") + "?conflicts=true").json()
    assert winner["_rev"] == branch and winner["_conflicts"] == ["1-branch"]
    confirm()
    expect(g("status")).to_contain_text("Review again")
    expect(g("submit")).to_be_hidden()
    assert not writes
    # Controlled invalid / ambiguous current metadata must never enable review.
    for wire in ['{"_id":"claim","_rev":REV,"_attachments":null}',
                 '{"_id":"claim","_rev":REV,"\\u005frev":REV}',
                 '{"_id":"claim","_rev":REV,"_deleted_conflicts":"bad"}',
                 '{"_id":"claim","_rev":REV,"_access":{}}',
                 '{"_id":"claim","_rev":REV,"pad":"' + "x"*262144 + '"}']:
        p.route(url("claim") + "?**", lambda r: r.fulfill(content_type="application/json", body=wire.replace("REV", json.dumps(single))), times=1)
        inspect(draft("claim", single))
        expect(g("status")).to_have_text(re.compile("Review unavailable|Could not verify"))
        expect(g("submit")).to_be_hidden()
    # A new winner before confirm stops the whole dispatch.
    review(draft("stale", stale))
    stale = save("stale", {"_rev": stale, "between": "review and confirm"})
    confirm()
    expect(g("status")).to_contain_text("Review again")
    assert not writes
    exact = ('[{"_id":' + json.dumps(id, ensure_ascii=False) + ',"_rev":' + json.dumps(rev) +
             ',"wide":9007199254740993,"n":1.2300e+9,"nested":{"a":1,"a":2}},\n' +
             json.dumps({"_id": "stale", "_rev": stale, "race": "input"}) + ',' +
             json.dumps({"_id": "reject", "_rev": refused, "reject": True}) + ']')
    review(exact)
    bodies = g("rows").locator("pre").all_text_contents()
    assert len(bodies) == 6 and "reviewed field" in bodies[0] and "9007199254740993" in bodies[1] and '1.2300e+9' in bodies[1]
    assert '"a":1,"a":2' in bodies[1] and g("input").input_value() == exact
    g("mode").select_option("create")
    expect(g("decision")).to_be_hidden()
    expect(g("rows")).to_be_empty()
    assert g("input").input_value() == exact
    g("mode").select_option("replace")
    review(exact)
    g("back").press("Enter")
    expect(g("input")).to_be_focused()
    assert g("input").input_value() == exact and not writes
    review(exact)
    shots = Path(os.environ["DOE_SCREENSHOTS"])
    shots.mkdir(parents=True, exist_ok=True)
    panel.screenshot(path=shots / "update-light.png")
    # Native CAS still decides each row when a writer races the final preflight.
    def race(route):
        save("stale", {"_rev": stale, "race": "other writer"})
        response = route.fetch(max_retries=0, max_redirects=0)
        assert response.status == 201
        assert [r.get("error","updated") for r in response.json()] == ["updated","conflict","forbidden"]
        route.fulfill(response=response)
    p.route(bulk, race, times=1)
    confirm()
    expect(g("status")).to_contain_text("Server outcomes")
    labels = g("rows").locator("li").all_text_contents()
    assert "Updated · 2-" in labels[0] and "Conflict" in labels[1] and "forbidden" in labels[2]
    assert writes == ['{"docs":' + exact + '}'] and "synthetic-private-reason" not in panel.text_content()
    stored = admin.get(url(id)).json()
    assert stored["wide"] == 9007199254740993 and "before" not in stored
    assert admin.get(url("stale")).json()["race"] == "other writer" and admin.get(url("reject")).json()["_rev"] == refused
    assert admin.get(url("untouched")).json() == {"_id":"untouched", "_rev":keep, "before":"reviewed field"}
    p.set_viewport_size({"width":360, "height":800})
    p.emulate_media(color_scheme="dark")
    assert p.evaluate("document.documentElement.scrollWidth === innerWidth")
    panel.screenshot(path=shots / "update-dark.png")

    review(draft("claim", single, changed="draft-only-content"))
    def ambiguous(route):
        response = route.fetch(max_retries=0, max_redirects=0)
        assert response.status == 201 and response.json()[0]["ok"]
        route.fulfill(status=201, json=[{"ok": True, "id": "claim", "rev": single}])
    p.route(bulk, ambiguous, times=1)
    confirm()
    expect(g("observe")).to_be_enabled()
    expect(g("mode")).to_be_disabled()
    assert admin.get(url("claim")).json()["changed"] == "draft-only-content" and len(writes) == 2
    assert "draft-only-content" not in p.evaluate("JSON.stringify(sessionStorage)")
    p.goto(base + "/_up")
    p.go_back(wait_until="commit")
    p.wait_for_function("sessionStorage.getItem('update-cache') === 'yes'")
    expect(p.locator("#account-status")).to_contain_text("previous workspace is closed")
    p.locator("#account-check").click()
    expect(p.locator("#account-recovery textarea")).to_have_value(draft("claim", single, changed="draft-only-content"))
    p.once("dialog", lambda dialog: dialog.accept())
    with p.expect_navigation(wait_until="domcontentloaded"):
        p.locator("#account-return").click()
    expand()
    expect(g("mode")).to_have_value("create")
    expect(g("mode")).to_be_disabled()
    expect(g("review")).to_be_hidden()
    expect(g("rows")).to_be_empty()
    g("observe").click()
    expect(g("rows")).to_contain_text("claim · Live · 2-")
    assert ("POST",keys) in requests
    g("ack").click()
    expect(g("mode")).to_be_enabled()
    assert len(writes) == 2

    curr = admin.get(url("claim")).json()["_rev"]
    g("mode").select_option("replace")
    review(draft("claim", curr, never="sent"))
    report = p.request.get(base + "/_session").json()
    report["userCtx"]["roles"].append("fixture-extra")
    p.route(base + "/_session", lambda route: route.fulfill(json=report), times=1)
    confirm()
    expect(p.locator("#account-status")).to_contain_text("roles changed")
    enter()
    review(draft("claim", curr, never="sent"))
    login(p.request, base, "DOE_ADMIN")
    confirm()
    expect(p.locator("#account-status")).to_contain_text("account changed")
    assert admin.get(url("claim")).json()["_rev"] == curr and len(writes) == 2

    # A read issued for the admin may complete after a silent cookie switch.
    enter()
    def switch_before_delivery(route):
        native = route.fetch(max_retries=0, max_redirects=0)
        assert native.status == 200 and native.json()["_rev"] == curr
        login(p.request, base, "DOE_TEST")
        route.fulfill(response=native)
    p.route(url("claim") + "?**", switch_before_delivery, times=1)
    inspect(draft("claim", curr, never="sent"))
    expect(p.locator("#account-status")).to_contain_text("account changed")
    expect(g("rows")).to_be_empty()
    assert len(writes) == 2
    login(p.request, base, "DOE_ADMIN")
    # On one shard the admin can replace; a separate reader has no native write admission.
    one, one_url = database(1, ["fixture-other"])
    rev1 = admin.put(one_url + "/only", data={"old":1}).json()["rev"]
    enter(one)
    review(draft("only", rev1, updated=True))
    confirm()
    expect(g("rows")).to_contain_text("Updated · 2-")
    verified = admin.get(one_url + "/only").json()
    assert verified["updated"] and "old" not in verified
    grant = grant_document_reader(admin, base, one, member)
    cleanup.callback(admin.delete, grant, headers={"X-Couch-Persist":"false"})
    login(p.request, base, "DOE_TEST")
    enter(one)
    count = len(requests)
    inspect(draft("only", verified["_rev"], denied=True))
    expect(g("status")).to_contain_text("unconfirmed")
    assert not any(u.startswith(one_url + "/") for _,u in requests[count:])
    assert admin.get(one_url + "/only").json() == verified
    print("PASS native q2 member and q1 admin replacement, original JSON wire, mixed race and validation, attachment/conflict and stale guards, actual committed ambiguous ack, shared receipt across BFCache, caller/role checks, standalone reader and desktop/360 dark keyboard.")


if __name__ == "__main__":
    base = os.environ["DOE_TEST_URL"].rstrip("/")
    if urlsplit(base).hostname not in ("127.0.0.1","::1"):
        raise ValueError("Use the disposable loopback release.")
    with sync_playwright() as runtime, ExitStack() as stack:
        exercise(runtime, stack, base)
