"""Single named-view removal through the native revision-checked design route."""
import os
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from fixtures import grant_document_reader


def login(api, base, profile):
    name = os.environ[profile + "_USER"]
    assert api.post(base + "/_session", data={"name": name, "password": os.environ[profile + "_PASSWORD"]}).ok
    assert api.get(base + "/_session").json()["userCtx"]["name"] == name


def exercise(runtime, stack, base):
    config = runtime.request.new_context(max_redirects=0)
    stack.callback(config.dispose)
    login(config, base, "DOE_ADMIN")
    browser = runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"),
                                      ignore_default_args=["--disable-back-forward-cache"])
    stack.callback(browser.close)
    page = browser.new_page(viewport={"width": 1120, "height": 800})
    page.add_init_script("""addEventListener('pageshow', e => {
      if (e.persisted) sessionStorage.setItem('remove-restored','yes');
    })""")
    login(page.request, base, "DOE_ADMIN")
    writes = []
    page.on("request", lambda r: writes.append((r.method, r.url)) if r.method != "GET" else None)
    el = lambda key: page.locator("#ve-" + key)
    design, name = "sales/測 +#?%", "daily /+?% 項"
    source = "function(d){if(d.total)emit(d._id,d.total);}"
    selected = {"map": source, "reduce": "_sum"}
    sibling = {"map": "function(d){\r\n if(d.total) emit(d._id,1);\r}", "reduce": "_count"}

    def enter():
        page.goto(base + "/_utils/v2/?" + urlencode({"db": db}))
        page.locator("#views > summary").click()
        el("panel").locator("summary").click()

    def load(v=name):
        el("design").fill(design)
        el("name").fill(v)
        el("load").click()

    def review():
        expect(el("remove")).to_be_visible()
        expect(el("remove")).to_be_enabled()
        el("remove").focus()
        expect(el("remove")).to_be_focused()
        el("remove").press("Enter")
        expect(el("back")).to_be_focused()
        expect(el("confirm")).to_have_text("Confirm view removal")

    def send(code):
        before = len(writes)
        with page.expect_response(lambda r: r.url == target and r.request.method == "PUT") as response:
            el("confirm").press("Enter")
        assert response.value.status == code and writes[before:] == [("PUT", target)]

    for shards in (1, 2):
        db = "remove-view-" + uuid4().hex
        url = base + "/" + db
        target = url + "/_design/" + quote(design, safe="")
        single = target + "/_view/" + quote(name, safe="")
        assert config.put(url + f"?q={shards}&n=1").status == 201
        stack.callback(config.delete, url)
        assert config.get(url).json()["cluster"]["q"] == shards
        security = url + "/_security"
        assert config.put(security, data={"members": {"names": [os.environ["DOE_TEST_USER"]]}}).ok
        assert config.put(url + "/sample", data={"total": 8}).ok
        views = {name: selected}
        design_body = {"language": "javascript", "views": views, "options": {"partitioned": False},
                       "custom": {"precision": [9007199254740993, -9007199254740993], "0": False}}
        if shards == 2:
            views.update({"lib": {"amount": "exports.unit = 1;"}, "sibling": sibling})
            design_body["_attachments"] = {"note.bin": {"content_type": "application/octet-stream", "data": "AAD/AAE="}}
        assert config.put(target, data=design_body).status == 201
        before = config.get(target).json()
        assert config.get(single).json()["rows"] == [{"key": None, "value": 8}]
        enter()
        if shards == 1:
            page.locator("#discover-views").click()
            page.locator("#named-view").select_option(label="_design/" + design + " · " + name)
            page.locator("#edit-selected-view").click()
            expect(el("map")).to_have_value(source)
            el("map").fill(source + " //draft")
            el("remove").click()
            expect(el("status")).to_contain_text("discard the draft")
            expect(el("confirm")).to_be_hidden()
            el("map").fill(source)
        else:
            load()
            expect(el("map")).to_have_attribute("readonly", "")
            expect(el("review")).to_be_hidden()

        initial_count = len(writes)
        review()
        assert el("removal-target").locator("dd").all_text_contents() == [db, "_design/" + design, name, before["_rev"]]
        shots = Path(os.environ["DOE_SCREENSHOTS"])
        shots.mkdir(parents=True, exist_ok=True)
        if shards == 1:
            el("panel").screenshot(path=shots / "remove-view-desktop.png")
            el("back").click()
            expect(el("confirm")).to_be_hidden()
            assert len(writes) == initial_count and config.get(target).json() == before
            review()
        else:
            page.set_viewport_size({"width": 360, "height": 800})
            page.emulate_media(color_scheme="dark")
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            el("panel").screenshot(path=shots / "remove-view-mobile.png")
            # Change a sibling after review. The fresh GET must invalidate the approval.
            edit = config.get(target).json()
            edit["views"]["sibling"]["reduce"] = "_sum"
            assert config.put(target, data=edit).ok
            el("confirm").click()
            expect(el("status")).to_contain_text("Removal was not sent")
            assert len(writes) == initial_count and config.get(single).ok
            el("load").click()
            el("accept").click()
            review()
            # A writer can still change the winning revision between preflight and PUT.
            def race(route):
                latest = config.get(target).json()
                latest["custom"]["concurrent"] = True
                assert config.put(target, data=latest).ok
                route.continue_()
            page.route(target, race, times=1)
            send(409)
            expect(el("status")).to_contain_text("409")
            assert config.get(single).ok
            el("load").click()
            el("accept").click()
            before = config.get(target).json()
            review()
        send(201)
        expect(el("status")).to_contain_text("Removed the saved view")
        after = config.get(target).json()
        assert config.get(single).status == 404
        expected = {**before, "views": {k:v for k,v in before["views"].items() if k != name}}
        assert after["_rev"] != before["_rev"] and {**after, "_rev": before["_rev"]} == expected
        if shards == 2:
            assert config.get(target + "/note.bin").body() == bytes([0, 0, 255, 0, 1])
            assert config.get(target + "/_view/sibling").json()["rows"] == [{"key": None, "value": 1}]
        load()
        expect(el("status")).to_contain_text("No such view" if shards == 2 else "Add a named view")
        expect(el("remove")).to_be_hidden()

        if shards == 1:
            # The opt-in standalone document reader supports only one shard and one replica.
            login(page.request, base, "DOE_TEST")
            grant = grant_document_reader(config, base, db, os.environ["DOE_TEST_USER"])
            try:
                assert config.put(security, data={"members":{"names":["other-fixture-member"]}}).ok
                assert page.request.get(url + "/sample").ok
                denial = page.request.get(target).status
                assert denial in (401, 403)
                enter()
                load()
                expect(el("status")).to_contain_text(str(denial))
                expect(el("remove")).to_be_hidden()
                assert config.get(target).json() == after
            finally:
                assert config.delete(grant, headers={"X-Couch-Persist":"false"}).ok
            login(page.request, base, "DOE_ADMIN")

    # A replicated leaf may appear while the same winning revision is still current.
    branch = url + "/_design/branched"
    assert config.put(branch, data={"views": {name: selected}}).ok
    winner = config.get(branch).json()["_rev"]
    enter()
    el("design").fill("branched")
    el("name").fill(name)
    el("load").click()
    review()
    count = len(writes)
    leaf = {"_id": "_design/branched", "_rev": "1-" + "0"*32, "views": {name: selected}}
    assert config.post(url + "/_bulk_docs", data={"new_edits":False, "docs":[leaf]}).ok
    latest = config.get(branch + "?conflicts=true").json()
    assert latest["_rev"] == winner and latest["_conflicts"] == [leaf["_rev"]]
    el("confirm").click()
    expect(el("status")).to_contain_text("Removal was not sent")
    assert len(writes) == count and config.get(branch).json()["views"][name] == selected

    # Reintroduce the fixture's target as admin for caller, receipt and denial checks.
    restore = config.get(target).json()
    restore["views"][name] = selected
    assert config.put(target, data=restore).ok
    stored = config.get(target).json()
    enter()
    load()
    review()
    count = len(writes)
    page.goto(base + "/_up")
    page.go_back(wait_until="commit")
    page.wait_for_function("sessionStorage.getItem('remove-restored') === 'yes'")
    expect(el("confirm")).to_be_hidden()
    assert len(writes) == count
    enter()
    load()
    review()
    # The account name can remain stable while its advertised roles change.
    live_report = page.request.get(base + "/_session").json()
    live_report["userCtx"]["roles"] = []
    page.route(base + "/_session", lambda r: r.fulfill(json=live_report), times=1)
    el("confirm").click()
    expect(page.locator("#account-status")).to_contain_text("roles changed")
    assert len(writes) == count and config.get(target).json() == stored
    enter()
    load()
    review()
    login(page.request, base, "DOE_TEST")
    el("confirm").click()
    expect(page.locator("#account-status")).to_contain_text("account changed")
    expect(el("removal-target")).to_be_empty()
    assert len(writes) == count and config.get(target).json() == stored
    enter()
    load()
    review()
    send(403)
    expect(el("status")).to_contain_text("View change rejected (HTTP 403)")
    assert config.get(target).json() == stored

    login(page.request, base, "DOE_ADMIN")
    enter()
    load()
    review()

    # A successful removal followed by a lost acknowledgement under a different caller.
    def uncertain(route):
        native = route.fetch(max_redirects=0)
        assert native.status == 201
        login(page.request, base, "DOE_TEST")
        route.fulfill(status=504, content_type="application/json", body='{"error":"timeout"}')
    page.route(target, uncertain, times=1)
    send(504)
    expect(page.locator("#account-status")).to_contain_text("account changed")
    expect(el("removal-target")).to_be_empty()
    expect(el("status")).to_be_empty()
    count = len(writes)
    assert config.get(single).status == 404 and config.get(target + "/note.bin").body() == bytes([0, 0, 255, 0, 1])
    login(page.request, base, "DOE_ADMIN")
    enter()
    expect(el("status")).to_contain_text("A previous view removal may have committed")
    el("load").click()
    expect(el("current")).to_contain_text("No such view on this revision.")
    el("accept").press("Enter")
    expect(el("remove")).to_be_hidden()
    assert len(writes) == count and all(m == "PUT" and "/_design/" in u for m,u in writes)


if __name__ == "__main__":
    base = os.environ["DOE_TEST_URL"].rstrip("/")
    origin = urlsplit(base)
    if origin.scheme != "http" or origin.hostname not in ("127.0.0.1", "::1") or origin.username or origin.path:
        raise ValueError("Use a dedicated disposable loopback HTTP server.")
    with sync_playwright() as runtime, ExitStack() as stack:
        exercise(runtime, stack, base)
    print("PASS one-view removal through native revision PUT, empty design, siblings, stubs, denial, BFCache and caller receipt")
