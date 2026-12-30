"""Read a bounded set of reviewed revisions through the real V2 document list."""
import json
import os
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from fixtures import grant_document_reader


def login(api, base, profile):
    user = os.environ[profile + "_USER"]
    assert api.post(base + "/_session", data={"name": user, "password": os.environ[profile + "_PASSWORD"]}).ok
    assert api.get(base + "/_session").json()["userCtx"]["name"] == user


def exercise(runtime, stack, base):
    admin = runtime.request.new_context(max_redirects=0)
    stack.callback(admin.dispose)
    login(admin, base, "DOE_ADMIN")
    browser = runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"),
                                      ignore_default_args=["--disable-back-forward-cache"])
    stack.callback(browser.close)
    page = browser.new_page(viewport={"width": 1120, "height": 800})
    page.add_init_script("addEventListener('pageshow',e=>{if(e.persisted) sessionStorage.setItem('export-restored','yes')})")
    login(page.request, base, "DOE_TEST")
    panel = page.locator("#page-export")
    boxes = panel.locator("input[type=checkbox]")
    button = page.locator("#export-download")
    status = page.locator("#export-status")
    requests, downloads = [], []
    page.on("request", lambda r: requests.append((r.method, r.url, r.post_data_json)) if r.method != "GET" else None)
    page.on("download", lambda d: downloads.append(d))
    id1, id2 = "east:001 測/+?#%", "east:002"
    for shards in (1, 2):
        db = "page-export-" + uuid4().hex
        url = base + "/" + db
        assert admin.put(url + f"?q={shards}&n=1&partitioned=true").status == 201
        stack.callback(admin.delete, url)
        assert admin.get(url).json()["cluster"]["q"] == shards
        if shards == 2:
            security = {"members": {"names": [os.environ["DOE_TEST_USER"]]}}
        else:
            security = {"members": {"names": ["separate-fixture-member"]}}
            grant = grant_document_reader(admin, base, db, os.environ["DOE_TEST_USER"])
            stack.callback(admin.delete, grant, headers={"X-Couch-Persist": "false"})
        assert admin.put(url + "/_security", data=security).ok
        docs = [{"_id": id1, "large": -9007199254740993, "note": "<literal>",
                 "_attachments": {"bytes.bin": {"content_type": "application/octet-stream", "data": "AP8="}}},
                {"_id": id2, "large": 9007199254740993},
                {"_id":"west:private", "area":"other partition"}]
        docs.extend({"_id":f"east:{i:03d}", "n":i} for i in range(3, 34))
        assert admin.post(url + "/_bulk_docs", data={"docs": docs}).status == 201
        assert admin.put(url + "/_design/control", data={"views": {}}).status == 201
        scope = {"db": db} if shards == 1 else {"db":db,"partition":"east"}
        entry = base + "/_utils/v2/?" + urlencode(scope)
        feed = url + ("" if shards == 1 else "/_partition/east") + "/_all_docs?include_docs=true"

        def open_panel():
            page.goto(entry)
            panel.locator("summary").click()
            expect(boxes.first).to_be_visible()

        open_panel()
        assert boxes.count() == (29 if shards == 1 else 30)
        labels = panel.locator("label").all_text_contents()
        assert not any("west:private" in x or "_design/" in x or "east:031" in x for x in labels)
        for idx in range(8):
            boxes.nth(idx).check()
        expect(boxes.nth(8)).to_be_disabled()
        boxes.first.uncheck()
        boxes.first.check()
        expect(page.locator("#export-count")).to_have_text("8 of 8 selected")
        page.locator("#export-clear").click()
        expect(button).to_be_disabled()
        boxes.first.focus()
        boxes.first.press("Space")
        boxes.nth(1).check()
        expect(page.locator("#export-count")).to_contain_text("2 of 8")
        assert [row.splitlines()[0] for row in page.locator("#export-selected li").all_inner_texts()] == [id1, id2]
        shots = Path(os.environ["DOE_SCREENSHOTS"])
        shots.mkdir(parents=True, exist_ok=True)
        if shards == 2:
            page.set_viewport_size({"width":360,"height":800})
            page.emulate_media(color_scheme="dark")
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        panel.screenshot(path=shots / ("export-desktop.png" if shards == 1 else "export-dark-360.png"))
        expected = [admin.get(url + "/" + quote(i, safe="")).json() for i in (id1,id2)]
        seq = admin.get(url).json()["update_seq"]
        before = len(requests)
        button.focus()
        with page.expect_download() as download:
            button.press("Enter")
        result = download.value
        assert result.suggested_filename == "doedb-documents.json"
        assert json.loads(result.path().read_bytes()) == expected
        assert expected[0]["_attachments"]["bytes.bin"]["stub"] is True
        assert requests[before:] == [("POST", feed, {"keys":[id1,id2]})]
        assert seq == admin.get(url).json()["update_seq"]
        if shards == 1:
            assert page.request.get(url + "/_partition/east").status == 403
            # New page: no remembered selection or lookahead export.
            page.locator("#results").get_by_role("link", name="Next page").click()
            panel.locator("summary").click()
            expect(button).to_be_disabled()
            assert not any(id1 in s for s in panel.locator("label").all_text_contents())
            continue

        downloads_before = len(downloads)
        update = {**expected[1], "changed":True}
        assert admin.put(url + "/" + quote(id2,safe=""), data=update).ok
        button.click()
        expect(status).to_contain_text("No file was created")
        expect(button).to_be_disabled()
        assert len(downloads) == downloads_before
        # No export from a different partition or malformed result.
        for mode in ("scope","oversize","denied","late","account","role","duplicates"):
            open_panel()
            boxes.first.check()
            before = len(requests)
            if mode == "duplicates":
                synthetic = '{"rows":[{"id":ID,"key":ID,"value":{"rev":REV},"doc":{"_id":ID,"_rev":REV,"x":1.2300e-4,"x":9007199254740993}}]}'
                wire = synthetic.replace("ID", json.dumps(id1)).replace("REV", json.dumps(expected[0]["_rev"]))
            def intercept(route):
                reply = route.fetch(max_redirects=0)
                assert reply.status == 200
                if mode == "scope":
                    r = reply.json()
                    r["rows"][0]["id"] = "west:private"
                    route.fulfill(json=r)
                elif mode == "oversize":
                    route.fulfill(status=200,content_type="application/json",body=" "*(256*1024)+reply.text())
                elif mode == "denied":
                    route.fulfill(status=403,content_type="application/json",body='{"error":"forbidden"}')
                elif mode == "duplicates":
                    route.fulfill(status=200,content_type="application/json",body=wire)
                elif mode == "account":
                    login(page.request,base,"DOE_ADMIN")
                    route.fulfill(response=reply)
                elif mode == "role":
                    report = page.request.get(base+"/_session").json()
                    report["userCtx"]["roles"].append("alternate-fixture-role")
                    page.route(base+"/_session",lambda r:r.fulfill(json=report),times=1)
                    route.fulfill(response=reply)
                else:
                    panel.locator("summary").click()
                    route.fulfill(response=reply)
            page.route(feed, intercept, times=1)
            if mode == "duplicates":
                with page.expect_download() as extra:
                    button.click()
                assert '"x":1.2300e-4,"x":9007199254740993' in extra.value.path().read_text()
                downloads_before += 1
            else:
                button.click()
                if mode in ("account","role","denied"):
                    expect(page.locator("#account-status")).to_contain_text("workspace is closed")
                    expect(panel).to_be_hidden()
                    if mode == "account":
                        login(page.request,base,"DOE_TEST")
                elif mode == "late":
                    expect(panel).not_to_have_attribute("open","")
                    panel.locator("summary").click()
                    expect(button).to_be_disabled()
                    expect(status).to_be_empty()
                else:
                    expect(status).to_contain_text("No file was created")
            assert len(downloads) == downloads_before
            assert requests[before:] == [("POST",feed,{"keys":[id1]})]

        open_panel()
        boxes.first.check()
        page.goto(base + "/_up")
        page.go_back(wait_until="commit")
        page.wait_for_function("sessionStorage.getItem('export-restored') === 'yes'")
        expect(panel).not_to_have_attribute("open","")
        print("PASS partition BFCache selection cleared on real history restore")
        # A deleted target invalidates the entire selection, including the remaining live row.
        login(page.request, base, "DOE_ADMIN")
        open_panel()
        boxes.first.check()
        boxes.nth(1).check()
        with page.expect_download() as privileged:
            button.click()
        assert [r["_id"] for r in json.loads(privileged.value.path().read_bytes())] == [id1, id2]
        last = admin.get(url + "/" + quote(id2, safe="")).json()["_rev"]
        assert admin.delete(url + "/" + quote(id2, safe="") + "?rev=" + last).ok
        before = len(downloads)
        button.click()
        expect(status).to_contain_text("No file was created")
        assert len(downloads) == before
        login(page.request, base, "DOE_TEST")
        # Separate, never-granted account on another protected database.
        other = url + "-denied"
        assert admin.put(other + "?n=1&q=1").status == 201
        stack.callback(admin.delete, other)
        assert admin.put(other+"/_security",data={"members":{"names":["other-fixture"]}}).ok
        assert page.request.post(other+"/_all_docs?include_docs=true",data={"keys":[id1]}).status==403
        page.goto(base+"/_utils/v2/?"+urlencode({"db":other.rsplit("/",1)[1]}))
        expect(page.locator("#status")).to_contain_text("does not have access")
        expect(panel).to_be_hidden()
    assert all(m=="POST" and u.endswith("/_all_docs?include_docs=true") for m,u,_ in requests)


if __name__=="__main__":
    base=os.environ["DOE_TEST_URL"].rstrip("/")
    origin=urlsplit(base)
    if origin.scheme!="http" or origin.hostname not in ("127.0.0.1","::1") or origin.path or origin.username:
        raise ValueError("Use a disposable loopback HTTP server.")
    with sync_playwright() as runtime, ExitStack() as stack:
        exercise(runtime, stack, base)
    print("PASS native q1 standalone reader and q2 partition member export, revision matching, bounds, retirement and zero UI writes")
