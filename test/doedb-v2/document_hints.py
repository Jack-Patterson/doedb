"""Current-document hints, supported fallback and same-document invalidation."""
import os
import secrets
from urllib.parse import quote, urlencode
from uuid import uuid4

from playwright.sync_api import expect


def check_document_hints(browser, fixture, base, evidence):
    user = "hint-" + uuid4().hex
    role = "field-observer"
    password = secrets.token_urlsafe(24)
    user_url = base + "/_users/org.couchdb.user:" + user
    name = user + "/field+notes"
    doc = "station/+ ?#% α"
    db_url = base + "/" + quote(name, safe="")
    doc_url = db_url + "/" + quote(doc, safe="")
    workspace = base + "/_utils/v2/?" + urlencode({"db": name, "doc": doc})
    endpoint = base + "/_doedb_capabilities/" + quote(name, safe="") + "?" + urlencode({"doc_id": doc})
    assert fixture.put(user_url, data={"name": user, "password": password, "type": "user", "roles": [role]}).ok
    context = browser.new_context(viewport={"width": 1160, "height": 780})
    try:
        assert fixture.put(db_url + "?q=1&n=1").ok
        def access(roles):
            assert fixture.put(db_url + "/_security", data={"members": {"roles": roles}}).ok
        access([role])
        rev = fixture.put(doc_url, data={"sample": "original"}).json()["rev"]
        page = context.new_page()
        mutations = []
        page.on("request", lambda r: mutations.append(r.method) if r.method in ("PUT", "DELETE") else None)
        page.goto(workspace)
        page.get_by_label("Username").fill(user)
        page.get_by_label("Password").fill(password)
        with page.expect_response(lambda r: r.url == endpoint) as observed:
            page.locator("#signin button").click()
        assert observed.value.status == 200 and observed.value.json()["document_submission"] == "admitted"
        assert observed.value.request.method == "GET" and observed.value.request.post_data is None
        assert "no-store" in observed.value.headers["cache-control"]
        hint = page.locator("#edit-hint")
        edit = page.locator("#edit-document")
        save = page.locator("#save-document")
        draft = page.locator("#draft")
        expect(hint).to_contain_text("advertises submitting edits")
        edit.focus()
        page.screenshot(path=evidence / "document-edit-hint-desktop.png")
        edit.press("Enter")
        draft.fill('{"sample":"unsent draft"}')
        access(["different-role"])
        with page.expect_response(lambda r: r.url.startswith(doc_url + "?rev=")) as denial:
            save.click()
        assert denial.value.status == 403
        expect(draft).to_have_value('{"sample":"unsent draft"}')
        expect(save).to_be_disabled()
        expect(hint).to_contain_text("Reopen the document")
        access([role])
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator("#close-editor").click()
        expect(hint).to_contain_text("advertises submitting edits")
        assert fixture.get(doc_url).json()["_rev"] == rev

        # Old endpoint, custom route, unfamiliar schemas and failed transport.
        for answer in [None, (404, {}), (200, {"version": 2, "document_submission": "not_admitted"}),
                       (200, {"version": 1, "operations": ["list_documents"]}),
                       (200, {"version": 1, "operations": ["read_document", "read_attachment"]}),
                       (200, {"version": 1, "operations": ["submit_document"]}),
                       (200, {"version": 1, "document_submission": "future"})]:
            def reply(route):
                if answer is None:
                    route.abort()
                else:
                    route.fulfill(status=answer[0], json=answer[1])
            page.route("**/_doedb_capabilities/**", reply)
            page.reload()
            expect(hint).to_contain_text("capability unavailable")
            edit.click()
            expect(draft).to_be_editable()
            expect(save).to_be_enabled()
            page.locator("#close-editor").click()
            page.unroute("**/_doedb_capabilities/**", reply)

        duplicate_hint = '{"version":1,"document_submission":"not_admitted","document_submission":"admitted"}'
        page.route(endpoint, lambda r: r.fulfill(content_type="application/json", body=duplicate_hint), times=1)
        page.reload()
        expect(hint).to_contain_text("capability unavailable")

        def read_only(route):
            route.fulfill(json={"version": 1, "document_submission": "not_admitted"})
        page.route(endpoint, read_only)
        page.reload()
        expect(edit).to_have_text("Review document")
        edit.click()
        expect(save).to_be_disabled()
        expect(page.locator("#delete-document")).to_be_enabled()
        page.locator("#close-editor").click()
        page.unroute(endpoint, read_only)

        # A verified caller is required after the initial asynchronous reads too.
        session_url = base + "/_session"
        page.route(session_url, lambda route: route.fulfill(status=503, body=""))
        page.route(session_url, lambda route: route.continue_(), times=1)
        page.reload()
        expect(page.locator("#account-status")).to_contain_text("Could not verify")
        expect(edit).to_be_hidden()
        page.unroute(session_url)

        # Keep the original record loaded while the same-origin cookie changes
        # in another client. A delayed initial report cannot enable this record.
        held = []
        page.route(endpoint, lambda route: held.append(route), times=1)
        with page.expect_request(lambda r: r.url == endpoint):
            page.reload()
        assert context.request.post(session_url, data={"name": os.environ["DOE_ADMIN_USER"],
                                                      "password": os.environ["DOE_ADMIN_PASSWORD"]}).ok
        held.pop().fulfill(json={"version": 1, "document_submission": "admitted"})
        expect(page.locator("#account-status")).to_contain_text("account changed")
        expect(page.locator("#document-editor")).to_be_hidden()
        expect(edit).to_be_hidden()
        page.unroute(endpoint)
        assert context.request.post(session_url, data={"name": user, "password": password}).ok

        def assert_copyable(text):
            expect(draft).to_have_value(text)
            expect(draft).to_be_enabled()
            draft.focus()
            draft.press("Control+a")
            assert draft.evaluate("el => el.selectionStart === 0 && el.selectionEnd === el.value.length")

        # The tab remains visible while another same-origin session replaces
        # its cookie. Both accounts can edit this DB. No visibility event fires.
        for action in ("open-existing", "open-new", "save", "delete", "create", "failed-save"):
            page.reload()
            expect(hint).to_contain_text("advertises submitting edits")
            opening = action.startswith("open-")
            launcher = page.locator("#new-document") if action in ("open-new", "create") else edit
            if not opening:
                launcher.click()
                if action == "create":
                    page.locator("#document-id").fill("never-created")
                draft.fill('{"sample":"keep visible"}')
                if action == "delete":
                    page.locator("#delete-document").click()
            assert not page.evaluate("document.hidden")
            if action != "failed-save":
                assert context.request.post(session_url, data={"name": os.environ["DOE_ADMIN_USER"],
                                                              "password": os.environ["DOE_ADMIN_PASSWORD"]}).ok
            page.route(session_url, lambda route: held.append(route), times=1)
            trigger = launcher if opening else page.locator("#confirm-delete") if action == "delete" else save
            with page.expect_request(lambda r: r.url == session_url):
                trigger.click()
            if opening:
                expect(page.locator("#document-editor")).to_be_hidden()
                expect(launcher).to_be_disabled()
            else:
                expect(save).to_be_disabled()
                expect(page.locator("#delete-document")).to_be_disabled()
                expect(page.locator("#confirm-delete")).to_be_disabled()
            request = held.pop()
            if action == "failed-save":
                request.fulfill(status=503, body="")
            else:
                request.continue_()
            page.unroute(session_url)
            if opening:
                expect(page.locator("#account-status")).to_contain_text("account changed")
                expect(page.locator("#document-editor")).to_be_hidden()
            elif action == "failed-save":
                expect(page.locator("#account-status")).to_contain_text("Could not verify")
                expect(page.locator("#account-recovery textarea")).to_have_count(0)
                page.locator("#account-check").click()
                expect(page.locator("#account-recovery textarea").first).to_have_value('{"sample":"keep visible"}')
            else:
                expect(page.locator("#account-status")).to_contain_text("No change was sent")
                expect(page.locator("#document-editor")).to_be_hidden()
                expect(page.locator("#account-recovery textarea")).to_have_count(0)
            assert mutations == ["PUT"]  # Only the earlier native role-revocation attempt.
            assert fixture.get(doc_url).json()["_rev"] == rev
            assert fixture.get(db_url + "/never-created").status == 404
            assert context.request.post(session_url, data={"name": user, "password": password}).ok

        # Each failure leaves both verbs locked and the unsent text selectable.
        # An unavailable hint cannot mask a failed session check.
        for failure in (401, 403, 503, "malformed", "network", "timeout"):
            page.reload()
            expect(hint).to_contain_text("advertises submitting edits")
            edit.click()
            text = '{"review":"preserve"}'
            draft.fill(text)
            page.locator("#delete-document").click()
            page.locator("#cancel-delete").press("Enter")
            assert_copyable(text)
            page.locator("#delete-document").click()
            page.route(session_url, lambda route: held.append(route))
            with page.expect_request(lambda r: r.url == session_url):
                page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            expect(save).to_be_disabled()
            expect(page.locator("#delete-document")).to_be_disabled()
            expect(page.locator("#delete-confirmation")).to_be_hidden()
            expect(page.locator("#confirm-delete")).to_be_disabled()
            page.locator("#confirm-delete").evaluate("el => el.click()")
            assert_copyable(text)
            pending = held.pop()
            if failure == "network":
                pending.abort()
            elif failure == "malformed":
                pending.fulfill(json={"ok": True, "userCtx": {"name": user}})
            elif failure != "timeout":
                pending.fulfill(status=failure, body="")
            expect(page.locator("#account-status")).to_contain_text("Could not verify", timeout=8000)
            if failure == "timeout":
                pending.abort()
            page.unroute(session_url)
            expect(page.locator("#document-editor")).to_be_hidden()
            expect(page.locator("#account-recovery textarea")).to_have_count(0)
            page.locator("#account-check").click()
            expect(page.locator("#account-recovery textarea")).to_have_value(text)
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#account-return").click()
        expect(hint).to_contain_text("advertises submitting edits")

        # Hold an old read hint independently of transport cancellation, then
        # deliver it after a newer native report on the very same route.
        page.evaluate("""() => {
          window.holdHint = () => {
            window.oldSignal = null;
            const original = window.fetch;
            window.fetch = (url, opts) => {
              if (!String(url).includes('_doedb_capabilities')) return original(url, opts);
              window.fetch = original;
              window.heldOptions = [opts.cache, opts.redirect, opts.mode];
              window.oldSignal = opts.signal;
              return new Promise(resolve => window.finishHint = () => resolve(Response.json({
                version: 1, document_submission: 'not_admitted'})));
            };
            document.dispatchEvent(new Event('visibilitychange'));
          };
          window.holdHint();
        }""")
        expect(hint).to_contain_text("Checking")
        page.wait_for_function("window.oldSignal !== null")
        assert page.evaluate("heldOptions") == ["no-store", "error", "same-origin"]
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(hint).to_contain_text("advertises submitting edits")
        assert page.evaluate("oldSignal.aborted")
        page.evaluate("finishHint()")
        expect(edit).to_have_text("Edit document")
        page.evaluate("""() => {
          holdHint();
          addEventListener('pagehide', () => sessionStorage.setItem('test.aborted', String(oldSignal.aborted)));
        }""")
        expect(hint).to_contain_text("Checking")
        page.wait_for_function("window.oldSignal !== null")
        page.get_by_role("link", name="Document list", exact=True).click()
        assert page.evaluate("sessionStorage.getItem('test.aborted')") == "true"
        expect(edit).to_be_hidden()
        page.get_by_role("link", name=doc, exact=True).click()
        expect(hint).to_contain_text("advertises submitting edits")
        edit.click()
        draft.fill('{"sample":"keep on sign out"}')
        page.locator("#delete-document").click()
        assert context.request.post(session_url, data={"name": os.environ["DOE_ADMIN_USER"],
                                                      "password": os.environ["DOE_ADMIN_PASSWORD"]}).ok
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(page.locator("#account-details")).to_contain_text("Original session not verified")
        expect(page.locator("#document-editor")).to_be_hidden()
        expect(page.locator("#account-recovery textarea")).to_have_count(0)
        assert context.request.post(base + "/_session", data={"name": user, "password": password}).ok
        page.locator("#account-check").click()
        copy = page.locator("#account-recovery textarea")
        expect(copy).to_have_value('{"sample":"keep on sign out"}')
        assert copy.evaluate("e => e.readOnly")
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator("#account-return").click()
        expect(hint).to_contain_text("advertises submitting edits")
        edit.click()
        draft.fill('{"sample":"expired draft"}')
        context.clear_cookies()
        save.click()
        expect(page.locator("#account-status")).to_contain_text("No change was sent")
        expired = page.request.put(doc_url, params={"rev": rev}, data={"sample": "native expired write"})
        assert expired.status == 401
        expect(page.locator("#document-editor")).to_be_hidden()
        expect(page.locator("#account-recovery textarea")).to_have_count(0)
        assert mutations == ["PUT"]
        assert fixture.get(doc_url).json()["_rev"] == rev
    finally:
        context.close()
        fixture.delete(db_url)
        assert fixture.delete(user_url, params={"rev": fixture.get(user_url).json()["_rev"]}).ok
