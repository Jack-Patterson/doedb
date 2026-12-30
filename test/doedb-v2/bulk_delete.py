"""Review and tombstone explicit revisions in disposable loopback databases."""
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
    def database(shards, names):
        name = "tomb-" + uuid4().hex
        url = base + "/" + name
        assert admin.put(url + f"?q={shards}&n=1").status == 201
        cleanup.callback(admin.delete, url)
        assert admin.put(url + "/_security", data={"members":{"names":names}}).ok
        assert admin.get(url).json()["cluster"]["q"] == shards
        return name, url
    db, root = database(2, [member])
    bulk = root + "/_bulk_docs"
    def target(id):
        return root + "/" + quote(id, safe="")
    def put(id, body):
        response = admin.put(target(id), data=body)
        assert response.ok
        return response.json()["rev"]
    def seed(id):
        return put(id, {"keep":"original", "n":9007199254740993})
    def leaf(id, rev):
        other = {"_id":id, "_rev":rev, "branch":"survives"}
        assert admin.post(bulk, data={"new_edits":False,"docs":[other]}).ok
        return other
    def pair(id, rev):
        return {"_id":id,"_rev":rev}
    def as_text(*pairs):
        return json.dumps(list(pairs), ensure_ascii=False)
    assert admin.put(root + "/_design/rules", data={"validate_doc_update":
        "function(n,o){if(o && n._deleted && n._id==='locked')throw({forbidden:'fixture-private-reason'});}"}).ok
    clean_id = "snow/雪 %?#"
    clean, raced, locked, fork, attached, stale, uncertain, untouched = [
        seed(id) for id in [clean_id, "raced", "locked", "fork", "attached", "stale", "uncertain", "untouched"]]
    fork = put("fork", {"_rev":fork, "stage":2})
    attached = put("attached",{"_rev":attached,"_attachments":{"f.bin":{"data":"AP8=","content_type":"application/octet-stream"}}})
    browser = rt.chromium.launch(executable_path=os.getenv("CHROMIUM"), ignore_default_args=["--disable-back-forward-cache"])
    cleanup.callback(browser.close)
    p = browser.new_page(viewport={"width":1120,"height":820})
    p.add_init_script("addEventListener('pageshow',e=>{if(e.persisted)sessionStorage.setItem('tomb-cache','yes')})")
    login(p.request, base, "DOE_TEST")
    g = lambda name: p.locator("#bulk-" + name)
    writes, reads = [], []
    def collect(r):
        if r.url == bulk and r.method == "POST": writes.append(r.post_data)
        elif r.url.startswith(root + "/"): reads.append((r.method, r.url))
    p.on("request", collect)
    def expand():
        summary = g("create").locator("summary")
        expect(summary).to_be_visible()
        summary.focus()
        expect(summary).to_be_focused()
        summary.press("Enter")
        expect(g("create")).to_have_attribute("open","")
    def enter(name=db):
        p.goto(base + "/_utils/v2/?db=" + name)
        expand()
        g("mode").select_option("delete")
    def inspect(text):
        g("input").fill(text)
        g("review").press("Enter")
    def review(text):
        inspect(text)
        expect(g("decision")).to_be_visible()
        expect(g("consent")).not_to_be_checked()
        expect(g("submit")).to_be_disabled()
    def consent():
        g("consent").focus()
        g("consent").press("Space")
        expect(g("submit")).to_be_enabled()
    def confirm():
        consent()
        g("submit").press("Enter")
    enter()
    for bad in [as_text({"_id":"x"}),as_text({"_id":"x","_rev":1}),as_text(pair("x","0-x")),
                as_text(pair("_design/x",clean)),as_text(pair("_local/x",clean)),
                as_text(pair("org.couchdb.user:x",clean)),as_text(pair("a",clean),pair("a",clean)),
                as_text({**pair("x",clean),"field":3}),as_text({**pair("x",clean),"_attachments":{}}),
                as_text({**pair("x",clean),"_deleted":True}),as_text({**pair("x",clean),"new_edits":False}),
                '[{"_id":"x","_rev":"1-a","\\u005frev":"1-b"}]',
                as_text(*(pair(str(i),clean) for i in range(11)))]:
        n = len(reads)
        inspect(bad)
        expect(g("status")).to_contain_text("containing only _id")
        assert len(reads) == n and not writes
    inspect(as_text(pair("attached",attached)))
    expect(g("status")).to_contain_text("Review unavailable")
    assert admin.get(target("attached") + "/f.bin").body() == b"\x00\xff"
    assert not any(path.endswith("/f.bin") for _,path in reads)
    for extra in [',"\\u005fid":"stale"', ',"_access":{}', ',"_attachments":null', ',"_deleted_conflicts":["1-gone"]']:
        wire = json.dumps(pair("stale",stale))[:-1] + extra + "}"
        p.route(target("stale") + "?**",lambda r:r.fulfill(content_type="application/json",body=wire),times=1)
        inspect(as_text(pair("stale",stale)))
        expect(g("status")).to_have_text(re.compile("Review unavailable|Could not verify"))
        expect(g("submit")).to_be_hidden()
    review(as_text(pair("stale",stale)))
    stale = put("stale", {"_rev":stale, "new":"kept"})
    confirm()
    expect(g("status")).to_contain_text("Review again")
    review(as_text(pair("stale",stale)))
    leaf("stale","1-different")
    confirm()
    expect(g("status")).to_contain_text("Review again")
    winner = admin.get(target("stale") + "?conflicts=true").json()
    assert winner["_rev"] == stale and winner["_conflicts"] == ["1-different"] and not writes
    assert admin.get(target("attached")).json()["_rev"] == attached

    pairs = [pair(clean_id, clean),pair("fork",fork),pair("raced",raced),pair("locked",locked)]
    draft = as_text(*pairs)
    review(draft)
    assert g("rows").locator("code").all_text_contents() == [r["_id"] for r in pairs]
    snapshots = g("rows").locator("pre").all_text_contents()
    assert len(snapshots) == 4 and "9007199254740993" in snapshots[0]
    assert [json.loads(x)["_rev"] for x in snapshots] == [r["_rev"] for r in pairs]
    consent()
    g("back").click()
    expect(g("input")).to_be_focused()
    review(draft)
    g("mode").select_option("replace")
    expect(g("decision")).to_be_hidden()
    g("mode").select_option("delete")
    review(draft)
    shots = Path(os.environ["DOE_SCREENSHOTS"])
    shots.mkdir(parents=True, exist_ok=True)
    g("create").screenshot(path=shots / "delete-light.png")
    assert not writes
    def race(route):
        # Both synthetic operations occur after the UI's final read.
        put("raced",{"_rev":raced,"concurrent":True})
        leaf("fork","1-late")
        response = route.fetch(max_redirects=0,max_retries=0)
        assert response.status == 201
        assert [row.get("error","ok") for row in response.json()] == ["ok","ok","conflict","forbidden"]
        route.fulfill(response=response)
    p.route(bulk,race,times=1)
    confirm()
    expect(g("status")).to_contain_text("competing revision live")
    labels = g("rows").locator("li").all_text_contents()
    assert "Tombstone recorded · 2-" in labels[0] and "Tombstone recorded · 3-" in labels[1]
    assert "Conflict" in labels[2] and "forbidden" in labels[3]
    assert len(writes) == 1 and json.loads(writes[0]) == {"docs":[{**r,"_deleted":True} for r in pairs]}
    assert admin.get(target(clean_id)).status == 404 and admin.get(target("fork")).json() == {"_id":"fork","_rev":"1-late","branch":"survives"}
    assert admin.get(target("raced")).json()["concurrent"] and admin.get(target("locked")).json()["_rev"] == locked
    assert "fixture-private-reason" not in g("create").text_content()
    p.set_viewport_size({"width":360,"height":800})
    p.emulate_media(color_scheme="dark")
    assert p.evaluate("document.documentElement.scrollWidth === innerWidth")
    g("create").screenshot(path=shots / "delete-dark.png")

    unknown = as_text(pair("uncertain",uncertain))
    review(unknown)
    def lost(route):
        actual = route.fetch(max_redirects=0,max_retries=0)
        assert actual.status == 201 and actual.json()[0]["ok"]
        route.fulfill(status=504)
    p.route(bulk,lost,times=1)
    confirm()
    expect(g("observe")).to_be_enabled()
    expect(g("mode")).to_be_disabled()
    receipt = "doedb-v2:bulk-create:" + json.dumps([member,db],separators=(",",":"))
    assert p.evaluate("k=>sessionStorage.getItem(k)",receipt) == '["uncertain"]'
    assert admin.get(target("uncertain")).status == 404 and len(writes) == 2
    p.goto(base + "/_up")
    p.go_back(wait_until="commit")
    p.wait_for_function("sessionStorage.getItem('tomb-cache') === 'yes'")
    expect(p.locator("#account-status")).to_contain_text("previous workspace is closed")
    p.locator("#account-check").click()
    expect(p.locator("#account-recovery textarea")).to_have_value(unknown)
    p.once("dialog",lambda dialog:dialog.accept())
    with p.expect_navigation(wait_until="domcontentloaded"):
        p.locator("#account-return").click()
    expand()
    expect(g("mode")).to_have_value("create")
    expect(g("mode")).to_be_disabled()
    expect(g("review")).to_be_hidden()
    g("observe").click()
    expect(g("rows")).to_contain_text("uncertain · Deleted · 2-")
    g("ack").click()
    expect(g("mode")).to_be_enabled()
    assert len(writes) == 2
    g("mode").select_option("delete")
    review(as_text(pair("untouched",untouched)))
    login(p.request,base,"DOE_ADMIN")
    confirm()
    expect(p.locator("#account-status")).to_contain_text("account changed")
    assert len(writes) == 2 and admin.get(target("untouched")).json()["_rev"] == untouched
    enter()
    review(as_text(pair("untouched",untouched)))
    report = p.request.get(base + "/_session").json()
    report["userCtx"]["roles"].append("fixture-extra")
    p.route(base + "/_session",lambda r:r.fulfill(json=report),times=1)
    confirm()
    expect(p.locator("#account-status")).to_contain_text("roles changed")
    assert len(writes) == 2 and admin.get(target("untouched")).json()["keep"] == "original"
    assert admin.get(target("attached") + "/f.bin").body() == b"\x00\xff"

    one, url = database(1, ["another-fixture-user"])
    rev = admin.put(url + "/admin-target",data={"original":True}).json()["rev"]
    reader = admin.put(url + "/reader-target",data={"original":True}).json()["rev"]
    enter(one)
    review(as_text(pair("admin-target",rev)))
    confirm()
    expect(g("rows")).to_contain_text("Tombstone recorded · 2-")
    assert admin.get(url + "/admin-target").status == 404
    grant = grant_document_reader(admin,base,one,member)
    cleanup.callback(admin.delete,grant,headers={"X-Couch-Persist":"false"})
    login(p.request,base,"DOE_TEST")
    enter(one)
    never = []
    p.on("request",lambda r:never.append(r.url) if r.url.startswith(url + "/") else None)
    inspect(as_text(pair("reader-target",reader)))
    expect(g("status")).to_contain_text("unconfirmed")
    assert not never and admin.get(url + "/reader-target").json()["_rev"] == reader
    print("PASS q2 member and q1 admin, exact reviewed projections/explicit consent, 4-row native tombstone/surviving sibling/conflict/validator, zero unintended changes, q1 reader refusal, committed HTTP 504, shared receipt/BFCache, caller/role checks, desktop/360 dark.")


if __name__ == "__main__":
    base = os.environ["DOE_TEST_URL"].rstrip("/")
    if urlsplit(base).hostname not in ("127.0.0.1","::1"):
        raise ValueError("Use the disposable loopback release.")
    with sync_playwright() as rt, ExitStack() as stack:
        exercise(rt, stack, base)
