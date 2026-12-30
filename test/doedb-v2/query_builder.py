"""Run on the disposable local fork with admin and ordinary cookie fixtures."""
import json
import os
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def login(api, base, who):
    assert api.post(base + "/_session", data={"name": os.environ[who + "_USER"],
                                              "password": os.environ[who + "_PASSWORD"]}).ok


def check(runtime, stack):
    base = os.environ["DOE_TEST_URL"].rstrip("/")
    admin = runtime.request.new_context()
    stack.callback(admin.dispose)
    login(admin, base, "DOE_ADMIN")
    db = "builder-" + uuid4().hex
    url = base + "/" + db
    assert admin.put(url + "?partitioned=true&q=2&n=1").status == 201
    stack.callback(admin.delete, url)
    assert admin.put(url + "/_security", data={"members": {"names": [os.environ["DOE_TEST_USER"]]}}).ok
    key = 'label "雪"'
    high = 9007199254740993
    docs = [{"_id": f"{part}:{i}", "measure": {"x": i}, key: high if i != 4 else high - 1,
             "tag": "null" if i % 2 else None, "available": i > 0}
            for part in ("east", "west") for i in range(5)]
    assert all("rev" in r for r in admin.post(url + "/_bulk_docs", data={"docs": docs}).json())
    for part in (False, True):
        assert admin.post(url + "/_index", data={"index": {"fields": ["measure.x"]}, "partitioned": part,
                         "name": "measure", "ddoc": "local" if part else "global"}).ok
    browser = runtime.chromium.launch(executable_path=os.environ.get("CHROMIUM"),
                                      ignore_default_args=["--disable-back-forward-cache"])
    stack.callback(browser.close)
    page = browser.new_page(viewport={"width": 1160, "height": 850})
    page.add_init_script("addEventListener('pageshow', e => {if(e.persisted) sessionStorage.setItem('fixture.builder.restored','yes')})")
    login(page.request, base, "DOE_TEST")
    entry = base + "/_utils/v2/?" + urlencode({"db": db})
    get = lambda suffix: page.locator("#builder-" + suffix)
    rows = get("filters").locator("fieldset")
    editor = page.locator("#query")
    traffic = []
    page.on("request", lambda r: traffic.append((urlsplit(r.url).path, r.method, r.post_data))
            if urlsplit(r.url).path.startswith("/" + db + "/") else None)

    def open_builder(part):
        page.goto(entry + ("&partition=east" if part else ""))
        page.locator("#explain > summary").click()
        get("toggle").press("Enter")
        expect(rows.first.get_by_label("Field path")).to_be_focused()

    def row(i, field, op, kind, value=None):
        if i == rows.count():
            get("add").press("Enter")
        r = rows.nth(i)
        r.get_by_label("Field path").fill(field)
        r.get_by_label("Operator").select_option(op)
        r.get_by_label("Value type").select_option(kind)
        if value is not None:
            r.get_by_label("Value", exact=True).fill(value)

    def apply():
        get("generate").press("Enter")
        expect(get("preview")).to_be_focused()
        wire = get("preview").text_content()
        get("apply").press("Enter")
        expect(editor).to_be_focused()
        assert editor.input_value() == wire
        return wire

    def send(endpoint, button):
        with page.expect_response(endpoint) as received:
            page.locator("#" + button).click()
        assert received.value.status == 200
        return received.value.json(), received.value.request.post_data

    for part in (False, True):
        open_builder(part)
        prefix = url + ("/_partition/east" if part else "")
        initial = len(traffic)
        prior = '{ "selector": { "manual": true } }'
        editor.fill(prior)
        for bad in ("$or", "measure..x", "a.$gt", "a\\.b"):
            row(0, bad, "$eq", "Number", "12")
            expect(get("generate")).to_be_disabled()
        row(0, "measure.x", "$gte", "Number", "02")
        expect(get("generate")).to_be_disabled()
        row(0, "measure.x", "$gte", "Number", "1e999")
        expect(get("generate")).to_be_disabled()
        row(0, "measure.x", "$gte", "Number", "1.00e+0")
        row(1, "measure.x", "$lt", "Number", "4")
        row(2, key, "$in", "Array", '[{"$gt":0}]')
        expect(get("generate")).to_be_disabled()
        row(2, key, "$in", "Array", f"[ {high} ]")
        get("limit").fill("51")
        expect(get("generate")).to_be_disabled()
        get("limit").fill("1")
        get("generate").click()
        expect(get("apply")).to_have_text("Replace existing JSON with preview")
        assert editor.input_value() == prior
        editor.fill(prior + " ")
        expect(get("review")).to_be_hidden()
        wire = apply()
        assert '1.00e+0' in wire and f"[ {high} ]" in wire
        assert len(traffic) == initial

        manual = {"selector": {"$and": [{"measure.x": {"$gte": 1}}, {"measure.x": {"$lt": 4}},
                                        {key: {"$in": [high]}}]}, "limit": 1}
        expected_plan = page.request.post(prefix + "/_explain", data=manual).json()
        plan, body = send(prefix + "/_explain", "plan")
        assert body == wire and plan["index"] == expected_plan["index"]
        assert plan["mrargs"]["start_key"] == expected_plan["mrargs"]["start_key"]
        assert plan["mrargs"]["end_key"] == expected_plan["mrargs"]["end_key"]
        expected = page.request.post(prefix + "/_find", data=manual).json()
        first, body = send(prefix + "/_find", "run-query")
        assert body == wire and first["docs"] == expected["docs"] and len(first["docs"]) == 1
        following, body = send(prefix + "/_find", "more-matches")
        assert json.loads(body)["bookmark"] == first["bookmark"]
        assert following["docs"] == page.request.post(prefix + "/_find", data={**manual, "bookmark": first["bookmark"]}).json()["docs"]
        assert following["docs"][0]["_id"] != first["docs"][0]["_id"]
        assert all(d["measure"]["x"] in (1, 2, 3) and d[key] == high and
                   (not part or d["_id"].startswith("east:")) for d in first["docs"] + following["docs"])
        assert [p for p, _, _ in traffic[initial:]] == [urlsplit(prefix).path + suffix for suffix in ("/_explain","/_find","/_find")]

        rows.nth(2).get_by_role("button", name="Remove filter 3").press("Enter")
        expect(rows.nth(1).get_by_label("Field path")).to_be_focused()
        rows.nth(1).get_by_role("button", name="Remove filter 2").press("Enter")
        get("limit").fill("20")
        for kind, val, ids in [("Text", "null", [1, 3]), ("Null", None, [0, 2, 4])]:
            row(0, "tag", "$eq", kind, val)
            apply()
            expect(page.locator("#more-matches")).to_be_hidden()
            result, body = send(prefix + "/_find", "run-query")
            expected_ids = [f"{p}:{i}" for p in (["east"] if part else ["east", "west"]) for i in ids]
            assert sorted(d["_id"] for d in result["docs"]) == sorted(expected_ids)
        row(0, "available", "$eq", "False")
        apply()
        flags, _ = send(prefix + "/_find", "run-query")
        assert sorted(d["_id"] for d in flags["docs"]) == (["east:0"] if part else ["east:0", "west:0"])
        row(0, "available", "$exists", "True")
        row(1, key, "$eq", "Number", str(high))
        wire = apply()
        out, body = send(prefix + "/_find", "run-query")
        assert body == wire and all(d[key] == high for d in out["docs"])
        assert len(out["docs"]) == (4 if part else 8)
        get("generate").click()
        shots = Path(os.environ["DOE_SCREENSHOTS"])
        shots.mkdir(parents=True, exist_ok=True)
        if part:
            page.set_viewport_size({"width": 360, "height": 800})
            for mode in ("light","dark"):
                page.emulate_media(color_scheme=mode)
                assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
                get("panel").screenshot(path=shots / ("builder-360-" + mode + ".png"))
        else:
            get("panel").screenshot(path=shots / "builder-desktop.png")
        get("toggle").click()
        expect(rows).to_have_count(0)
        assert not get("preview").text_content()
        assert editor.input_value() == wire

    open_builder(False)
    marker = "unapplied-" + uuid4().hex
    row(0, "tag", "$eq", "Text", marker)
    get("generate").click()
    page.goto(base + "/_up")
    login(page.request, base, "DOE_ADMIN")
    page.go_back()
    expect(get("panel")).to_be_hidden()
    expect(rows).to_have_count(0)
    assert marker not in page.content()
    print("History pageshow.persisted:", page.evaluate("sessionStorage.getItem('fixture.builder.restored') === 'yes'"))
    print("PASS native global and partition Find/Explain, bounds, exact tokens, duplicate fields, null/text, bookmarks, invalid input, replacement, account history and responsive controls.")


if __name__ == "__main__":
    with sync_playwright() as runtime, ExitStack() as stack:
        check(runtime, stack)
