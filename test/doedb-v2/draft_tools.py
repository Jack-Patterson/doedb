"""Local JSON tools on the built V2 release, using disposable native documents."""
import json
import os
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from fixtures import grant_document_reader


def exercise(p, cleanup):
    base = os.environ["DOE_TEST_URL"]
    member = os.environ["DOE_TEST_USER"]
    fixture = p.request.new_context()
    cleanup.callback(fixture.dispose)

    def login(api, role):
        assert api.post(base + "/_session", data={"name": os.environ[role + "_USER"],
                                                  "password": os.environ[role + "_PASSWORD"]}).ok

    login(fixture, "DOE_ADMIN")
    name = "draft-tools-" + uuid4().hex
    api = base + "/" + name
    assert fixture.put(api + "?q=1&n=1").status == 201
    cleanup.callback(fixture.delete, api)
    assert fixture.put(api + "/_security", data={"members": {"names": [member]}}).ok
    assert fixture.put(api + "/second", data={"wide": 9007199254740993}).ok
    browser = p.chromium.launch(executable_path=os.getenv("CHROMIUM"),
                                ignore_default_args=["--disable-back-forward-cache"])
    cleanup.callback(browser.close)
    page = browser.new_page(viewport={"width": 1160, "height": 820})
    login(page.request, "DOE_TEST")
    page.add_init_script("addEventListener('pageshow',e=>{if(e.persisted)sessionStorage.setItem('fixture.draft.cached','yes')})")
    entry = base + "/_utils/v2/?db=" + name
    page.goto(entry)
    def el(ident):
        return page.locator("#" + ident)
    traffic = []
    page.on("request", lambda r: traffic.append((r.method, urlsplit(r.url).path)))
    page.locator("#new-document").click()
    el("document-id").fill("field-note")
    draft = el("draft")
    tools = el("draft-tools")

    def button(label):
        return tools.get_by_role("button", name=label, exact=True)

    status = tools.get_by_role("status")
    initial = len(traffic)
    compact = r'{"9":null,"2":true,"wide":9007199254740993,"dup":1.2500e+2,"dup":[-0,false,"雪\n\""]}'
    raw = '  ' + compact.replace('"雪', '"\\u96ea').replace('"dup"', r'"du\u0070"', 1) + '  '
    draft.fill(raw)
    button("Check JSON").press("Enter")
    expect(status).to_contain_text("Valid JSON object")
    button("Format").click()
    pretty = draft.input_value()
    assert '\n  "9": null,\n  "2": true' in pretty and pretty.count('"dup"') == 2
    assert '1.2500e+2' in pretty and '9007199254740993' in pretty and '-0' in pretty
    button("Undo formatting").click()
    assert draft.input_value() == raw
    button("Compact").click()
    assert draft.input_value() == compact
    # Changing the element value without an input event must also defeat undo.
    draft.evaluate("t => t.value = '{}'")
    button("Undo formatting").click()
    assert draft.input_value() == "{}"
    draft.fill(raw)
    button("Format").click()
    draft.fill('{"manual":  true}')
    expect(button("Undo formatting")).to_be_hidden()
    too_wide = '{"x":' + '[' * 20 + ','.join(['1'] * 2000) + ']' * 20 + '}'
    for bad, action, message in [('{"private-marker":,}',"Format","Invalid JSON"),
                                 ('{"_rev":"old"}',"Compact","underscore"), ('null',"Check JSON","top level"),
                                 ('{"x":"' + 'x'*65536+'"}',"Format","65,536"),
                                 (too_wide, "Format", "output exceeds"),
                                 ('{"x":'+'['*50+'0'+']'*50+'}',"Format","too complex")]:
        draft.fill(bad)
        button(action).click()
        expect(status).to_contain_text(message)
        assert draft.input_value() == bad and "private-marker" not in status.inner_text()
    draft.fill('{"_rev":"old"}')
    el("save-document").click()
    expect(el("editor-message")).to_contain_text("underscore")
    draft.fill(raw)
    button("Compact").click()
    assert len(traffic) == initial

    def save():
        with page.expect_response(lambda r: r.request.method == "PUT" and urlsplit(r.url).path == "/" + name + "/field-note") as seen:
            el("save-document").click()
        return seen.value

    created = save()
    assert created.ok and created.request.post_data == compact
    doc_url = api + "/field-note"
    stored = fixture.get(doc_url)
    pairs = json.loads(stored.text(), object_pairs_hook=list)
    assert dict(pairs)["wide"] == 9007199254740993
    print("Native GET duplicated field occurrences:", sum(k=="dup" for k,_ in pairs),
          "original exponent spelling present:", "1.2500e+2" in stored.text())
    expect(page).to_have_url(entry + "&doc=field-note")
    expect(el("document-json")).to_contain_text(dict(pairs)["_rev"])
    attachment = fixture.put(doc_url+"/note.txt", params={"rev": dict(pairs)["_rev"]},
                             data=b"saved note", headers={"Content-Type":"text/plain"})
    assert attachment.ok
    page.reload()
    expect(el("document-json")).to_contain_text(attachment.json()["rev"])
    el("edit-document").click()
    edit = '{"wide":9007199254740993,"samples":[1.2500e+2,null,true]}'
    draft.fill(edit)
    button("Format").press("Enter")
    formatted = draft.input_value()
    assert "1.2500e+2" in formatted and "_attachments" not in formatted
    shots = Path(os.environ["DOE_SCREENSHOTS"])
    shots.mkdir(parents=True,exist_ok=True)
    page.screenshot(path=shots/"draft-desktop.png")
    saved = save()
    assert saved.ok and '1.2500e+2' in saved.request.post_data
    assert fixture.get(doc_url+"/note.txt").body() == b"saved note"
    expect(el("document-json")).to_contain_text(fixture.get(doc_url).json()["_rev"])
    expect(el("document-editor")).to_be_hidden()
    el("edit-document").click()
    draft.fill(edit)
    button("Format").click()
    before = fixture.get(doc_url).json()
    assert fixture.put(doc_url, data={**before,"concurrent":True}).ok
    assert save().status == 409
    expect(draft).to_have_attribute("readonly","")
    expect(tools).to_be_hidden()
    assert fixture.get(doc_url).json()["concurrent"] is True
    page.once("dialog", lambda d:d.accept())
    el("close-editor").click()
    expect(el("document-json")).to_contain_text("concurrent")
    page.goto(entry)
    el("explain").locator(":scope > summary").click()
    draft, tools = el("query"), el("query-tools")
    raw = ' { "selector": {"wide": 9007199254740993}, "limit": 1 } '
    draft.fill(raw)
    el("builder-toggle").click()
    el("builder-filters").get_by_label("Field path").fill("wide")
    el("builder-generate").click()
    expect(el("builder-review")).to_be_visible()
    initial = len(traffic)
    button("Format").click()
    expect(el("builder-review")).to_be_hidden()
    assert len(traffic)==initial
    with page.expect_response(lambda r:urlsplit(r.url).path=="/"+name+"/_find") as seen:
        el("run-query").click()
    assert seen.value.json()["docs"][0]["_id"] in ("field-note","second")
    assert seen.value.request.post_data == draft.input_value() and "9007199254740993" in seen.value.request.post_data
    expect(el("more-matches")).to_be_visible()
    initial = len(traffic)
    button("Compact").click()
    expect(el("more-matches")).to_be_hidden()
    expect(el("find-results")).to_be_empty()
    assert len(traffic)==initial
    page.set_viewport_size({"width":360,"height":800})
    for mode in ("light","dark"):
        page.emulate_media(color_scheme=mode)
        tools.scroll_into_view_if_needed()
        assert page.evaluate("document.documentElement.scrollWidth===innerWidth")
        page.screenshot(path=shots/("query-360-"+mode+".png"))
    el("explain").locator(":scope > summary").click()
    el("explain").locator(":scope > summary").click()
    expect(button("Undo formatting")).to_be_hidden()
    button("Format").click()
    page.goto(base+"/_up")
    login(page.request,"DOE_ADMIN")
    page.go_back(wait_until="commit")
    expect(el("account-status")).to_contain_text("previous workspace is closed")
    expect(tools).to_be_hidden()
    expect(el("account-recovery").locator("textarea")).to_have_count(0)
    assert page.evaluate("sessionStorage.getItem('fixture.draft.cached')") == "yes"

    # Separate database with a positive document-read grant only.
    reader_db = name + "-read"
    reader_url = base + "/" + reader_db
    assert fixture.put(reader_url + "?q=1&n=1").status == 201
    cleanup.callback(fixture.delete, reader_url)
    assert fixture.put(reader_url + "/_security", data={"members": {"names": ["other-fixture"]}}).ok
    assert fixture.put(reader_url + "/field-note", data={"x": 1}).ok
    grant = grant_document_reader(fixture, base, reader_db, member)
    cleanup.callback(fixture.delete, grant, headers={"X-Couch-Persist": "false"})
    login(page.request, "DOE_TEST")
    page.goto(base + "/_utils/v2/?db=" + reader_db + "&doc=field-note")
    page.get_by_role("button", name="Review document", exact=True).click()
    expect(el("draft")).to_have_attribute("readonly","")
    expect(el("draft-tools")).to_be_hidden()
    print("PASS new/edit/query JSON, zero tool requests, lexical fidelity, explicit save/find, native conflict, protected metadata, attachment, reader and actual BFCache.")


if __name__ == "__main__":
    with sync_playwright() as runtime, ExitStack() as cleanup:
        exercise(runtime, cleanup)
