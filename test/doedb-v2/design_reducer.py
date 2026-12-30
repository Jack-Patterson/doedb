"""Edit one existing reducer through the workbench on a disposable native release."""
import os
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import quote, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from remove_view import login


def exercise(runtime, stack, base):
    db = "reducer-" + uuid4().hex
    url = base + "/" + db
    design, view = "totals/#?% 雪", "amount /?#%"
    identity = "_design/" + design
    target = url + "/_design/" + quote(design, safe="")
    original = "function(keys, values, rereduce) {\r\n  return sum(values);\r}"
    new = "function(keys, values, rereduce) {\n  return sum(values) * (rereduce ? 1 : 2);\n}"
    replacement = "function(keys, values, rereduce) { return 7; }"
    admin = runtime.request.new_context(max_redirects=0)
    stack.callback(admin.dispose)
    login(admin, base, "DOE_ADMIN")
    assert admin.put(url + "?q=2&n=1").status == 201
    stack.callback(admin.delete, url)
    assert admin.put(url + "/_security", data={"members": {"names": [os.environ["DOE_TEST_USER"]]}}).ok
    assert admin.put(url + "/reading", data={"reading": 4}).ok
    fixture = {"language": "javascript", "views": {view: {"reduce": original,
               "map": "function(d){\r\nif(d.reading)emit(null,d.reading);\r}"},
               "lib": {"util": "exports.id = 1;"}, "sibling": {"map": "function(d){ emit(null, 1); }"}},
               "custom": {"wide": [9007199254740993, -9007199254740993]},
               "_attachments": {"sample.bin": {"content_type": "application/octet-stream", "data": "AAD/AAE="}}}
    assert admin.put(target, data=fixture).status == 201
    first = admin.get(target).json()
    browser = runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"), ignore_default_args=["--disable-back-forward-cache"])
    stack.callback(browser.close)
    page = browser.new_page(viewport={"width": 1120, "height": 820})
    page.add_init_script("addEventListener('pageshow', e=>{if(e.persisted)sessionStorage.setItem('reducer-restored','yes')})")
    login(page.request, base, "DOE_ADMIN")
    traffic = []
    page.on("request", lambda req: traffic.append((req.method, req.url)))
    el = lambda k: page.locator("#ve-" + k)
    item = lambda k: page.locator("#design-" + k)
    writes = lambda: sum(method == "PUT" and path == target for method, path in traffic)
    entry = base + "/_utils/v2/?db=" + db

    def inspect():
        page.goto(entry)
        page.locator("#designs > summary").press("Enter")
        item("list").press("Enter")
        expect(item("choice").locator("option")).to_have_count(1)
        item("read").press("Enter")
        expect(item("title")).to_have_text(identity)
        item("field").select_option(label="views")
        item("member").select_option(label=view)

    def start():
        inspect()
        item("edit-reducer").press("Enter")
        expect(el("custom")).to_be_editable()
        expect(el("map")).to_be_hidden()
        expect(el("reduce-label")).to_be_hidden()
        expect(el("remove")).to_be_hidden()

    def review(source):
        before = len(traffic)
        el("custom").fill(source)
        el("review").press("Enter")
        expect(el("back")).to_be_focused()
        assert el("new").text_content() == source
        expect(el("custom")).to_be_hidden()
        expect(el("status")).to_contain_text(view)
        assert len(traffic) == before

    # A historical workbench read does not admit an edit against a newer winner.
    inspect()
    assert admin.put(target, data={**first, "sibling-update": 1}).ok
    item("edit-reducer").click()
    expect(el("status")).to_contain_text("no longer the winner")
    expect(el("custom")).to_be_hidden()
    start()
    el("review").click()
    expect(el("confirm")).to_be_hidden()
    review(new)
    assert el("old").text_content() == original
    current = admin.get(target).json()
    expect(el("status")).to_contain_text(current["_rev"])
    shots = Path(os.environ["DOE_SCREENSHOTS"])
    shots.mkdir(parents=True, exist_ok=True)
    for mode, width in (("light", 1120), ("dark", 360)):
        page.set_viewport_size({"width": width, "height": 820})
        page.emulate_media(color_scheme=mode)
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        el("panel").screenshot(path=shots / ("reducer-" + mode + ".png"))
    assert admin.put(target, data={**current, "sibling-update": 2}).ok
    el("confirm").click()
    expect(el("status")).to_contain_text("was not sent")
    expect(el("custom")).to_have_value(new)
    assert writes() == 0
    el("load").click()
    el("accept").click()
    before = admin.get(target).json()
    review(new)
    with page.expect_response(lambda r: r.url == target and r.request.method == "PUT") as saved:
        el("confirm").press("Enter")
    assert saved.value.status == 201
    expect(el("status")).to_contain_text("Saved")
    after = admin.get(target).json()
    expected = {**before, "_rev": saved.value.json()["rev"], "views": {**before["views"],
                view: {**before["views"][view], "reduce": new}}}
    assert after == expected and writes() == 1
    assert admin.get(target + "/sample.bin").body() == bytes([0, 0, 255, 0, 1])
    assert not any("sample.bin" in p or "/_view/" in p for _, p in traffic)
    rows = admin.get(target + "/_view/" + quote(view, safe="")).json()["rows"]
    assert rows == [{"key": None, "value": 8}], rows

    # Acknowledgement lost after an actual commit. Recovery survives a reload.
    start()
    review(replacement)
    def lost(route):
        assert route.fetch(max_redirects=0).status == 201
        route.fulfill(status=502, body="")
    page.route(target, lost, times=1)
    el("confirm").click()
    expect(el("status")).to_contain_text("Outcome unconfirmed")
    expect(el("custom")).to_have_value(replacement)
    assert writes() == 2 and admin.get(target).json()["views"][view]["reduce"] == replacement
    page.reload()
    page.locator("#views > summary").click()
    el("panel").locator("summary").click()
    el("load").click()
    expect(el("current")).to_contain_text(replacement)
    el("accept").click()
    expect(el("custom")).to_be_editable()
    assert writes() == 2

    # Same-user BFCache can recover the edited text; it cannot restore the confirmation.
    review(new)
    page.goto(base + "/_up")
    page.go_back(wait_until="commit")
    page.wait_for_function("sessionStorage.getItem('reducer-restored') === 'yes'")
    expect(el("confirm")).to_be_hidden()
    page.locator("#account-check").click()
    expect(page.locator("#account-recovery textarea").last).to_have_value(new)
    assert writes() == 2

    # A silently changed cookie before confirmation cannot send a write.
    start()
    review(new)
    login(page.request, base, "DOE_TEST")
    el("confirm").click()
    expect(page.locator("#account-status")).to_contain_text("previous workspace is closed")
    assert writes() == 2 and admin.get(target).json()["views"][view]["reduce"] == replacement
    start()
    review(new)
    with page.expect_response(lambda r: r.url == target and r.request.method == "PUT") as denied:
        el("confirm").click()
    assert denied.value.status == 403
    expect(el("status")).to_contain_text("403")
    expect(el("custom")).to_have_value(new)
    expect(el("custom")).to_be_visible()
    assert writes() == 3 and admin.get(target).json()["views"][view]["reduce"] == replacement

    # Real allowed commit, then a held acknowledgement and a changed-role report.
    login(page.request, base, "DOE_ADMIN")
    start()
    review(new)
    report = page.request.get(base + "/_session").json()
    report["userCtx"]["roles"].append("fixture-extra")
    held = []
    def hold(route):
        native = route.fetch(max_redirects=0)
        assert native.status == 201
        held.append((route, native))
        page.evaluate("window.reducerAcknowledged = true")
    page.route(target, hold, times=1)
    el("confirm").click()
    page.wait_for_function("window.reducerAcknowledged === true")
    assert held
    page.route(base + "/_session", lambda r: r.fulfill(json=report), times=1)
    held[0][0].fulfill(response=held[0][1])
    expect(page.locator("#account-status")).to_contain_text("previous workspace is closed")
    assert writes() == 4 and admin.get(target).json()["views"][view]["reduce"] == new
    expect(el("status")).not_to_contain_text("Saved")
    page.goto(entry)
    page.locator("#views > summary").click()
    el("panel").locator("summary").click()
    expect(el("status")).to_contain_text("may have committed")
    el("load").click()
    expect(el("current")).to_contain_text(new)
    el("accept").click()

    # Add a real lower-generation sibling without changing the native winner.
    start()
    review(replacement)
    winner = admin.get(target).json()
    sibling = {"_id": identity, "_rev": "2-" + "a"*32, "_revisions": {
        "start": 2, "ids": ["a"*32, first["_rev"].split("-", 1)[1]]}, "views": fixture["views"]}
    result = admin.post(url + "/_bulk_docs", data={"new_edits": False, "docs": [sibling]})
    assert result.ok
    observed = admin.get(target + "?conflicts=true").json()
    assert observed["_rev"] == winner["_rev"] and sibling["_rev"] in observed["_conflicts"]
    el("confirm").click()
    expect(el("status")).to_contain_text("was not sent")
    expect(el("custom")).to_have_value(replacement)
    assert writes() == 4 and admin.get(target + "?conflicts=true").json() == observed
    print("PASS native q2/n1 reducer preservation, 201/403, exact revisions and same-winner sibling; uncertain and held acknowledgements, session switch, role report and genuine BFCache. Four browser PUTs: three committed, one rejected.")


if __name__ == "__main__":
    base = os.environ["DOE_TEST_URL"].rstrip("/")
    if urlsplit(base).hostname not in ("127.0.0.1", "::1"):
        raise ValueError("Use a disposable loopback listener.")
    with sync_playwright() as runtime, ExitStack() as stack:
        exercise(runtime, stack, base)
