"""Exercise document writes on a disposable database. See README.md."""
import base64
import os
import re
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from document_hints import check_document_hints


base = os.environ["DOE_TEST_URL"].rstrip("/")
admin = os.environ["DOE_ADMIN_USER"]
member = os.environ["DOE_TEST_USER"]
evidence = Path(os.environ["DOE_SCREENSHOTS"])
evidence.mkdir(parents=True, exist_ok=True)
database = "crud-" + uuid4().hex
db_url = base + "/" + database
workspace = base + "/_utils/v2/?db=" + database
manual_id = "weather/north α"
doc_url = db_url + "/" + quote(manual_id, safe="")
large = 9007199254740993


def signin(page, username, password):
    page.goto(workspace)
    form = page.locator("#signin")
    form.get_by_label("Username").fill(username)
    form.get_by_label("Password").fill(password)
    form.get_by_role("button", name="Sign in", exact=True).click()
    expect(page.locator("#identity")).to_contain_text(username)


def save(page, status=201):
    with page.expect_response(lambda r: r.request.method == "PUT") as result:
        page.locator("#save-document").click()
    assert result.value.status == status, result.value.status
    return result.value


def confirm_delete(page, status=200):
    page.locator("#delete-document").click()
    expect(page.locator("#cancel-delete")).to_be_focused()
    with page.expect_response(lambda r: r.request.method == "DELETE") as result:
        page.locator("#confirm-delete").click()
    assert result.value.status == status, result.value.status


def check_replicated_leaves(page, fixture):
    source_name = database + "-source"
    source = base + "/" + source_name
    assert fixture.put(source).status == 201
    try:
        assert fixture.put(source + "/_security", data={"members": {"names": [member]}}).ok
        # The server may see a different loopback port inside a container.
        origin = os.getenv("DOE_REPLICATION_URL", base).rstrip("/")
        auth = {"basic": {"username": member, "password": os.environ["DOE_TEST_PASSWORD"]}}
        replication = {"source": {"url": origin + "/" + source_name, "auth": auth},
                       "target": {"url": origin + "/" + database, "auth": auth}, "doc_ids": ["branches"]}
        assert fixture.put(source + "/branches", data={"branch": "root"}).ok
        assert fixture.post(base + "/_replicate", data=replication).json()["ok"]
        root = fixture.get(db_url + "/branches").json()["_rev"]
        for url, label in [(source, "source"), (db_url, "target")]:
            encoded = base64.b64encode(label.encode()).decode()
            body = {"_rev": root, "branch": label, "_attachments": {
                "note.txt": {"content_type": "text/plain", "data": encoded}}}
            assert fixture.put(url + "/branches", data=body).ok
        assert fixture.post(base + "/_replicate", data=replication).json()["ok"]
        current = fixture.get(db_url + "/branches?conflicts=true").json()
        survivor, = current["_conflicts"]
        other = fixture.get(db_url + "/branches?rev=" + survivor).json()
        page.goto(workspace + "&doc=branches")
        expect(page.locator("#detail-status")).to_contain_text(current["_rev"])
        page.locator("#edit-document").click()
        page.locator("#delete-document").click()
        question = page.locator("#delete-question")
        expect(question).to_contain_text("Delete revision " + current["_rev"])
        expect(question).to_contain_text("Other live revisions and their attachments can remain")
        writes = []
        page.on("request", lambda r: writes.append(r.method) if r.method in ("PUT", "DELETE", "POST") else None)
        page.locator("#confirm-delete").press("Enter")
        expect(page.locator("#delete-result")).to_have_text(
            "Deleted revision " + current["_rev"] + ". The current live revision is shown in the inspector.")
        expect(page.locator("#detail-status")).to_contain_text(survivor)
        expect(page.locator("#document-json")).to_contain_text(other["branch"])
        page.locator("#edit-document").click()
        expect(page.locator("#editor-context")).to_contain_text(survivor)
        page.locator("#close-editor").click()
        assert writes == ["DELETE"]
        assert fixture.get(db_url + "/branches").json()["_rev"] == survivor
        assert fixture.get(db_url + "/branches/note.txt").text() == other["branch"]
        page.reload()
        expect(page.locator("#detail-status")).to_contain_text(survivor)
        expect(page.locator("#delete-result")).to_be_hidden()
    finally:
        assert fixture.delete(source).ok


def check_partition(page, fixture):
    name = database + "-parts"
    url = base + "/" + name
    assert fixture.put(url + "?partitioned=true").status == 201
    try:
        assert fixture.get(url).json()["props"]["partitioned"] is True
        assert fixture.put(url + "/_security", data={"members": {"names": [member]}}).ok
        page.goto(base + "/_utils/v2/?db=" + name)
        page.locator("#new-document").click()
        field = page.locator("#document-id")
        field.fill("unpartitioned")
        save(page, 400)
        field.fill("north:")
        page.locator("#generate-id").click()
        doc_id = field.input_value()
        assert re.fullmatch("north:[0-9a-f]{32}", doc_id)
        page.locator("#draft").fill('{"reading": 9007199254740993}')
        save(page)
        expect(page.locator("#document-json")).to_contain_text(str(large))
        rows = fixture.get(url + "/_partition/north/_all_docs").json()["rows"]
        assert [row["id"] for row in rows] == [doc_id]
        page.locator("#edit-document").click()
        page.locator("#draft").fill('{"reading": 22}')
        save(page)
        expect(page.locator("#document-json")).to_contain_text('"reading": 22')
        page.locator("#edit-document").click()
        confirm_delete(page)
        expect(page.locator("#detail-status")).to_have_text("No current document was returned.")
        assert fixture.get(url + "/_partition/north/_all_docs").json()["rows"] == []
    finally:
        assert fixture.delete(url).ok


def check_unconfirmed(page, fixture):
    page.locator("#new-document").click()
    page.locator("#document-id").fill("slow")
    draft = page.locator("#draft")
    draft.fill('{"reading": 7}')
    held = []
    page.clock.install()
    def lose_acknowledgement(route):
        assert route.fetch().status == 201
        held.append(route)

    page.route(db_url + "/slow", lose_acknowledgement)
    with page.expect_request(lambda r: r.method == "PUT"):
        page.locator("#save-document").click()
    page.clock.fast_forward(31000)
    expect(page.locator("#editor-message")).to_contain_text("outcome is unknown")
    expect(draft).to_have_value('{"reading": 7}')
    expect(page.locator("#save-document")).to_be_disabled()
    assert len(held) == 1
    held.pop().abort()
    page.unroute(db_url + "/slow")
    with page.expect_popup() as opened:
        page.locator("#latest-document").click()
    expect(opened.value.locator("#document-json")).to_contain_text('"reading": 7')
    expect(draft).to_have_value('{"reading": 7}')
    opened.value.close()
    page.once("dialog", lambda d: d.accept())
    page.locator("#close-editor").click()
    expect(page.locator("#document-json")).to_contain_text('"reading": 7')
    assert fixture.get(db_url + "/slow").json()["_rev"].startswith("1-")


def check_gateway_responses(context, fixture):
    page = context.new_page()
    page.goto(workspace)
    doc_id = "gateway"
    endpoint = db_url + "/" + doc_id
    commits = []
    requests = []
    page.on("request", lambda r: requests.append(r.method) if r.method in ("PUT", "DELETE") else None)
    for generation, status in enumerate([502, 500, 503, 408, 201, 201, 201, 201, 201, 504], start=1):
        creating = generation == 1
        deleting = status == 504
        page.locator("#new-document" if creating else "#edit-document").click()
        if creating:
            page.locator("#document-id").fill(doc_id)
        draft = page.locator("#draft")
        body = '{"reading": %d}' % generation
        draft.fill(body)

        def replace_ack(route):
            result = route.fetch(max_retries=0, max_redirects=0)
            assert result.status == (200 if deleting else 201)
            commits.append(result.json()["rev"])
            if generation == 5:
                ack = result.text().strip()
                route.fulfill(status=status, content_type="application/json", body='{"ok":false,' + ack[1:])
            elif status == 201:
                wrong = {6: "", 7: commits[-2], 8: "8-wrong", 9: "2-other"}[generation]
                headers = result.headers
                if generation in (7, 9):
                    headers["etag"] = '"' + wrong + '"'
                route.fulfill(response=result, headers=headers, json={**result.json(), "rev": wrong})
            else:
                route.fulfill(status=status, content_type="text/plain", body="Synthetic response")

        page.route(endpoint + "*", replace_ack)
        if deleting:
            confirm_delete(page, status)
        else:
            save(page, status)
        expect(page.locator("#editor-message")).to_contain_text("outcome is unknown")
        expect(page.locator("#save-document")).to_be_disabled()
        expect(page.locator("#delete-document")).to_be_disabled()
        expect(draft).to_have_value(body)
        # A fresh read must show the committed result, including the tombstone on delete.
        with page.expect_popup() as opened:
            page.locator("#latest-document").click()
        review = opened.value
        if deleting:
            expect(review.locator("#detail-status")).to_contain_text("not found")
            rows = fixture.post(db_url + "/_all_docs", data={"keys": [doc_id]}).json()["rows"]
            assert rows[0]["value"] == {"deleted": True, "rev": commits[-1]}
        else:
            expect(review.locator("#detail-status")).to_contain_text(commits[-1])
            expect(review.locator("#document-json")).to_contain_text('"reading": ' + str(generation))
            assert fixture.get(endpoint).json()["reading"] == generation
        expect(page.locator("#save-document")).to_be_disabled()
        expect(draft).to_have_value(body)
        assert commits[-1].startswith(str(generation) + "-")
        assert requests == ["DELETE" if deleting else "PUT"]
        requests.clear()
        page.close()
        page = review
        page.on("request", lambda r: requests.append(r.method) if r.method in ("PUT", "DELETE") else None)
    page.close()


def check_expired_session(browser, fixture):
    context = browser.new_context()
    page = context.new_page()
    signin(page, member, os.environ["DOE_TEST_PASSWORD"])
    page.locator("#new-document").click()
    page.locator("#document-id").fill("expired")
    context.clear_cookies()
    page.locator("#save-document").click()
    expect(page.locator("#account-status")).to_contain_text("No change was sent")
    expect(page.locator("#document-editor")).to_be_hidden()
    expect(page.locator("#account-recovery textarea")).to_have_count(0)
    assert page.request.put(db_url + "/expired", data={"sample": "native expired create"}).status == 401
    assert fixture.get(db_url + "/expired").status == 404
    context.close()


def exercise(browser, fixture):
    context = browser.new_context(viewport={"width": 1160, "height": 780})
    page = context.new_page()
    signin(page, member, os.environ["DOE_TEST_PASSWORD"])
    page.locator("#new-document").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#document-id")).to_be_focused()
    page.locator("#document-id").fill(manual_id)
    draft = page.locator("#draft")
    message = page.locator("#editor-message")
    for invalid, feedback in [("[1]", "valid JSON object"), ('{"_rev":"x"}', "underscore")]:
        draft.fill(invalid)
        page.locator("#save-document").click()
        expect(message).to_contain_text(feedback)
    body = '{ "reading": 9007199254740993, "samples": [-9223372036854775808, 1.25e+2] }'
    draft.fill(body)
    assert save(page).request.post_data == body
    inspect = page.locator("#document-json")
    expect(inspect).to_contain_text(str(large))
    initial = fixture.get(doc_url).json()
    assert initial["reading"] == large and initial["samples"][0] == -9223372036854775808
    attachment = fixture.put(doc_url + "/note.txt?rev=" + initial["_rev"], data=b"field note",
                             headers={"Content-Type": "text/plain"})
    assert attachment.ok
    revision = attachment.json()["rev"]
    page.reload()
    page.locator("#edit-document").click()
    expect(draft).to_be_focused()
    assert "_attachments" not in draft.input_value()
    expect(page.locator("#editor-context")).to_contain_text(revision)
    expect(page.locator("#document-id")).to_be_hidden()
    draft.fill(draft.input_value().replace("samples", "observations"))
    page.screenshot(path=evidence / "crud-desktop-light.png")
    response = save(page)
    assert parse_qs(urlsplit(response.url).query)["rev"] == [revision]
    assert str(large) in response.request.post_data
    expect(inspect).to_contain_text("observations")
    assert fixture.get(doc_url + "/note.txt").body() == b"field note"
    assert fixture.get(doc_url).json()["reading"] == large

    page.locator("#field").select_option("reading")
    page.locator("#edit-document").click()
    draft.fill('{"reading": 9007199254740994}')
    newer = fixture.get(doc_url).json()
    newer["observer"] = "another session"
    assert fixture.put(doc_url, data=newer).ok
    save(page, 409)
    expect(message).to_contain_text("no longer current")
    expect(draft).to_have_value('{"reading": 9007199254740994}')
    expect(page.locator("#save-document")).to_be_disabled()
    with page.expect_popup() as opened:
        page.locator("#latest-document").click()
    latest = opened.value
    expect(latest.locator("#document-json")).to_contain_text("another session")
    assert fixture.get(doc_url).json()["reading"] == large
    page.once("dialog", lambda d: d.accept())
    page.locator("#close-editor").click()
    latest.close()

    expect(page.locator("#field")).to_have_value("reading")
    page.locator("#field").select_option(index=0)
    expect(inspect).to_contain_text("another session")
    page.locator("#edit-document").click()
    expect(draft).to_have_value(re.compile("another session"))
    newer = fixture.get(doc_url).json()
    newer["observer"] = "third session"
    assert fixture.put(doc_url, data=newer).ok
    confirm_delete(page, 409)
    expect(message).to_contain_text("no longer current")
    page.locator("#close-editor").click()
    assert fixture.get(doc_url).json()["observer"] == "third session"

    page.set_viewport_size({"width": 360, "height": 740})
    page.emulate_media(color_scheme="dark")
    page.locator("#new-document").click()
    page.locator("#document-id").fill(manual_id)
    draft.fill('{"reading":22}')
    save(page, 409)
    expect(message).to_contain_text("already exists")
    page.locator("#document-id").fill("")
    assert page.locator("#document-editor").evaluate("d => d.scrollWidth <= d.clientWidth")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    expect(message).to_be_empty()
    page.locator("#document-editor").evaluate("d => { d.scrollTop = 0; }")
    page.screenshot(path=evidence / "crud-mobile-dark.png")
    created = urlsplit(save(page).url).path.rsplit("/", 1)[-1]
    assert re.fullmatch("[0-9a-f]{32}", created)
    expect(inspect).to_contain_text(created)
    page.locator("#edit-document").click()
    page.locator("#delete-document").click()
    expect(page.locator("#delete-question")).to_contain_text(created)
    page.locator("#cancel-delete").press("Enter")
    assert fixture.get(db_url + "/" + created).ok
    confirm_delete(page)
    expect(page.locator("#detail-status")).to_have_text("No current document was returned.")
    assert fixture.get(db_url + "/" + created).status == 404

    check_expired_session(browser, fixture)
    check_gateway_responses(context, fixture)
    check_replicated_leaves(page, fixture)
    check_partition(page, fixture)
    page.goto(workspace)
    check_unconfirmed(page, fixture)
    # Remove membership after loading the editor. Only the server decides this write.
    page.get_by_role("link", name=manual_id, exact=True).click()
    page.locator("#edit-document").click()
    draft.fill('{"observer":"pending"}')
    assert fixture.put(db_url + "/_security", data={"members": {"names": ["elsewhere"]}}).ok
    save(page, 403)
    expect(message).to_contain_text("server denied")
    expect(draft).to_have_value('{"observer":"pending"}')
    expect(page.locator("#save-document")).to_be_disabled()
    expect(page.locator("#delete-document")).to_be_disabled()
    expect(draft).to_have_value('{"observer":"pending"}')
    assert fixture.get(doc_url).json()["observer"] == "third session"
    # A separate native denial for deleting an already opened revision.
    assert fixture.put(db_url + "/_security", data={"members": {"names": [member]}}).ok
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#close-editor").click()
    page.locator("#edit-document").click()
    assert fixture.put(db_url + "/_security", data={"members": {"names": ["elsewhere"]}}).ok
    confirm_delete(page, 403)
    expect(message).to_contain_text("server denied")
    expect(page.locator("#delete-document")).to_be_disabled()
    assert fixture.get(doc_url).json()["observer"] == "third session"
    context.close()

    page = browser.new_page()
    signin(page, admin, os.environ["DOE_ADMIN_PASSWORD"])
    page.locator("#new-document").click()
    page.locator("#document-id").fill("north:")
    page.locator("#generate-id").click()
    generated = page.locator("#document-id").input_value()
    assert re.fullmatch("north:[0-9a-f]{32}", generated)
    draft = page.locator("#draft")
    draft.fill('{"station":"A"}')
    save(page)
    expect(page.locator("#document-json")).to_contain_text('"station": "A"')
    expect(page.locator("#edit-hint")).to_contain_text("advertises submitting edits")
    page.locator("#edit-document").click()
    draft.fill('{"station":"B"}')
    save(page)
    expect(page.locator("#document-json")).to_contain_text('"station": "B"')
    page.locator("#edit-document").click()
    confirm_delete(page)
    expect(page.locator("#detail-status")).to_have_text("No current document was returned.")
    assert fixture.get(db_url + "/" + generated).status == 404
    page.close()


with sync_playwright() as runtime:
    fixture = runtime.request.new_context(http_credentials={
        "username": admin, "password": os.environ["DOE_ADMIN_PASSWORD"],
        "origin": base, "send": "always"})
    assert fixture.put(db_url).status == 201
    try:
        assert fixture.put(db_url + "/_security", data={"members": {"names": [member]}}).ok
        browser = runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        exercise(browser, fixture)
        check_document_hints(browser, fixture, base, evidence)
        browser.close()
    finally:
        assert fixture.delete(db_url).ok
        fixture.dispose()
print("PASS — ordinary member and administrator document CRUD")
