"""Read-only browser smoke test. See README.md for the disposable fixture."""
import base64
import hmac
import json
import time
import os
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from playwright.sync_api import sync_playwright, expect

base = os.environ["DOE_TEST_URL"].rstrip("/")
evidence = Path(os.environ["DOE_SCREENSHOTS"])
evidence.mkdir(parents=True, exist_ok=True)
with sync_playwright() as runtime:
    browser = runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"))
    special = 'sensor/"α"&+#<tag>'
    field_url = (base + "/_utils/v2/?db=project&from=field-note%2F30&doc=field-note%2F30#"
                 + urlencode({"field": special}))
    member = browser.new_context(viewport={"width": 360, "height": 740}, color_scheme="dark")
    entry = member.new_page()
    entry.goto(field_url)
    signin = entry.get_by_role("form", name="Sign in to this workspace")
    expect(signin).to_be_visible()
    expect(entry.locator("#document-json")).to_have_count(0)
    assert entry.evaluate("document.documentElement.scrollWidth === innerWidth")
    entry.screenshot(path=evidence / "signin-mobile.png")
    username = signin.get_by_label("Username")
    password = signin.get_by_label("Password")
    submit = signin.get_by_role("button", name="Sign in", exact=True)
    username.fill(os.environ["DOE_TEST_USER"])
    password.fill("incorrect-fixture-password")

    def check_pending(route):
        expect(submit).to_be_disabled()
        expect(signin).to_contain_text("Signing in…")
        route.continue_()

    entry.route(base + "/_session", check_pending, times=1)
    with entry.expect_response(lambda r: r.url == base + "/_session" and r.request.method == "POST") as failed:
        submit.click()
    assert failed.value.status == 401
    expect(signin).to_contain_text("Check your credentials")
    expect(password).to_be_empty()
    expect(entry).to_have_url(field_url)
    expect(entry.locator("#document-json")).to_have_count(0)

    password.fill(os.environ["DOE_TEST_PASSWORD"])
    with entry.expect_response(lambda r: r.url == base + "/_session" and r.request.method == "POST") as success:
        password.press("Enter")
    assert success.value.ok
    assert any(cookie["name"] == "AuthSession" for cookie in member.cookies())
    assert "token" not in parse_qs(success.value.request.post_data, keep_blank_values=True)
    expect(entry.get_by_text("Signed in as " + os.environ["DOE_TEST_USER"])).to_be_visible()
    expect(entry.locator("#field")).to_have_value(special)
    assert list(json.loads(entry.locator("#document-json").inner_text())) == [special]
    expect(entry).to_have_url(field_url)
    expect(signin).to_be_hidden()
    member.close()

    two_factor = browser.new_context()
    protected = two_factor.new_page()
    protected.goto(field_url)
    form = protected.get_by_role("form", name="Sign in to this workspace")
    form.get_by_label("Username").fill(os.environ["DOE_TOTP_USER"])
    secret_input = form.get_by_label("Password")
    code_input = form.get_by_label("One-time code (optional)")
    secret_input.fill(os.environ["DOE_TOTP_PASSWORD"])
    code_input.fill("invalid")
    form.get_by_role("button", name="Sign in", exact=True).click()
    expect(form).to_contain_text("Check your credentials")
    expect(secret_input).to_be_empty()
    expect(code_input).to_be_empty()
    expect(protected).to_have_url(field_url)
    # Default CouchDB TOTP configuration uses SHA-1, 30-second steps and six digits.
    counter = (int(time.time()) // 30).to_bytes(8, "big")
    digest = hmac.digest(base64.b32decode(os.environ["DOE_TOTP_KEY"]), counter, "sha1")
    offset = digest[-1] & 15
    value = int.from_bytes(digest[offset:offset + 4], "big") & 0x7fffffff
    secret_input.fill(os.environ["DOE_TOTP_PASSWORD"])
    code_input.fill(f"{value % 1000000:06d}")
    code_input.press("Enter")
    expect(protected.locator("#field")).to_have_value(special)
    expect(protected).to_have_url(field_url)
    expect(protected.get_by_text("Signed in as " + os.environ["DOE_TOTP_USER"])).to_be_visible()
    assert any(cookie["name"] == "AuthSession" for cookie in two_factor.cookies())
    two_factor.close()

    context = browser.new_context(viewport={"width": 1160, "height": 780})
    find_requests = []
    context.on("request", lambda req: find_requests.append(req.url)
               if urlsplit(req.url).path.endswith("/_find") else None)
    page = context.new_page()
    page.goto(base + "/_utils/v2/")
    page.get_by_role("link", name="Sign in through the classic interface").click()
    page.get_by_placeholder("Username").fill(os.environ["DOE_TEST_USER"])
    page.get_by_placeholder("Password").fill(os.environ["DOE_TEST_PASSWORD"])
    with page.expect_response(lambda r: "/_session" in r.url and r.request.method == "POST") as login:
        page.get_by_role("button", name="Log In").click()
    assert login.value.ok
    page.goto(base + "/_utils/v2/")
    expect(page.get_by_text("Signed in as " + os.environ["DOE_TEST_USER"])).to_be_visible()
    expect(page.get_by_role("status")).to_contain_text("Directory access is restricted")
    expect(page.locator("#signin")).to_be_hidden()
    page.screenshot(path=evidence / "directory.png")

    def open_database(name):
        page.get_by_role("link", name="DoeDB").click()
        page.get_by_label("Open a database by name").fill(name)
        page.get_by_role("button", name="Open database").click()

    open_database("project")
    panel = page.locator("#explain")
    expect(panel).to_be_visible()
    assert not panel.evaluate("el => el.open")
    panel.locator("summary").focus()
    page.keyboard.press("Enter")
    editor = panel.get_by_label("Mango query JSON")
    button = panel.get_by_role("button", name="Explain query")
    endpoint = base + "/project/_explain"
    sent = []
    page.on("request", lambda req: sent.append(req.post_data) if req.url == endpoint else None)
    assert panel.locator("#plan-status").evaluate(
        'el => el.checkVisibility() && el.getAttribute("aria-live") === "polite"')
    editor.fill("{")
    button.click()
    expect(panel.get_by_text("Enter valid JSON to explain this query.")).to_be_visible()
    assert not sent
    query = '{ "selector": { "reading": {"$gt":9007199254740993}, "title":"Weather observation" } }'
    editor.fill(query)
    assert not sent
    with page.expect_response(lambda r: r.url == endpoint) as plan:
        button.click()
    assert plan.value.ok and sent == [query]
    actual = plan.value.json()
    expect(panel.locator("#plan-status")).to_contain_text(actual["index"]["name"])
    panel.get_by_text("Raw plan JSON", exact=True).click()
    raw = panel.get_by_role("region", name="Raw plan JSON")
    assert raw.text_content() == plan.value.text()
    assert "9007199254740993" in raw.text_content()
    for mode, width in [("dark", 360), ("light", 1160)]:
        page.emulate_media(color_scheme=mode)
        page.set_viewport_size({"width": width, "height": 780})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        panel.screenshot(path=evidence / f"explain-{mode}.png")
    # Controlled planner shapes supplement the real server response above.
    for fixture, expected in [
        (None, "No selected index"),
        ({"index": None, "index_candidates": []}, "No selected index"),
        ({"index": {"name": "chosen"}, "covering": False, "index_candidates": [
            {"index": {"name": "other"}, "analysis": {
                "covering": True, "reasons": [{"name": "field_mismatch"}]}}]}, "Covering: no"),
    ]:
        page.route(endpoint, lambda route: route.fulfill(json=fixture) if fixture is not None
                   else route.fulfill(content_type="application/json", body="null"))
        button.click()
        expect(panel.locator("#plan-status")).to_contain_text(expected)
        if expected == "Covering: no":
            expect(panel.get_by_text("other · Covering: yes — field_mismatch")).to_be_visible()
        page.unroute(endpoint)
    shared = {"ddoc": "_design/shared", "name": "by-reading"}
    mixed = {"index": {**shared, "type": "json"}, "index_candidates": [
        {"index": {**shared, "type": kind}} for kind in ("text", "nouveau")]}
    page.route(endpoint, lambda route: route.fulfill(json=mixed))
    button.click()
    expect(panel.locator("#plan-status")).to_have_text("Selected index: _design/shared · by-reading (json)")
    expect(panel.get_by_role("listitem")).to_have_text([
        "_design/shared · by-reading (text)", "_design/shared · by-reading (nouveau)"])
    expect(panel.get_by_role("heading", name="Planned scan")).to_have_count(0)
    page.unroute(endpoint)
    editor.fill('{"selector": 7}')
    with page.expect_response(lambda r: r.url == endpoint) as rejected:
        button.click()
    assert rejected.value.status == 400
    expect(panel.locator("#plan-status")).to_have_text("The server rejected this Mango query.")
    editor.fill(query)
    denied = context.request.post(base + "/private/_explain", data=query,
                                  headers={"Content-Type": "application/json"})
    assert denied.status in (401, 403)
    page.route(endpoint, lambda route: route.fulfill(status=403, body="private fixture detail"))
    button.click()
    expect(panel.locator("#plan-status")).to_have_text("This session cannot explain queries here.")
    assert not panel.locator("#plan-results").inner_text()
    page.unroute(endpoint)
    held = []
    page.route(endpoint, lambda route: held.append(route))
    with page.expect_request(lambda r: r.url == endpoint):
        button.click()
    expect(panel.locator("#plan-status")).to_have_text("Requesting a plan…")
    expect(button).to_be_focused()
    expect(button).to_have_attribute("aria-disabled", "true")
    submitted = len(sent)
    page.keyboard.press("Enter")
    page.keyboard.press("Space")
    editor.fill("{}")
    assert len(sent) == submitted and len(held) == 1
    expect(panel.locator("#plan-status")).to_be_empty()
    held.pop().fulfill(json={"index": {"name": "stale"}})
    expect(button).to_be_enabled()
    with page.expect_request(lambda r: r.url == endpoint):
        button.click()
    open_database("private")
    held.pop().abort()
    page.unroute(endpoint)
    expect(page.locator("#status")).to_contain_text("does not have access")
    expect(panel).to_be_hidden()

    open_database("plan-pair")
    panel.locator("summary").click()
    editor.fill('{"selector":{"reading":{"$gt":0}},"fields":["reading"]}')
    with page.expect_response(lambda r: r.url == base + "/plan-pair/_explain") as pair:
        button.press("Enter")
    assert pair.value.ok
    expect(button).to_be_focused()
    expect(panel.locator("#plan-status")).to_have_text("Selected index: _design/alpha · by-reading (json) · Covering: yes")
    expect(panel.get_by_text("_design/beta · by-reading (json) · Covering: yes — alphabetically_comes_after")).to_be_visible()
    expect(panel.get_by_text("_all_docs (special) — unfavored_type", exact=True)).to_be_visible()
    panel.get_by_text("Raw plan JSON", exact=True).click()
    assert raw.text_content() == pair.value.text()

    open_database("scope-fixture")
    panel.locator("summary").click()
    page.set_viewport_size({"width": 360, "height": 740})
    editor.fill('{"partition":"north","selector":{"reading":{"$gte":9007199254740993,'
                '"$lte":9223372036854775807}},"sort":[{"reading":"desc"}]}')
    button.press("Enter")
    expect(panel.get_by_text("These are index scan keys. The full selector can exclude documents within this range.",
                             exact=True)).to_be_visible()
    expect(panel.locator("dt")).to_have_text(["Partition", "Start key", "End key", "Direction"])
    expect(panel.locator("dd")).to_have_text([
        '"north"', '[9223372036854775807,"<MAX>"]', '[9007199254740993]', '"rev"'])
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    panel.screenshot(path=evidence / "planned-scan-mobile.png")
    scope_endpoint = base + "/scope-fixture/_explain"
    partial = '{"mrargs":{"partition":null,"end_key":[1.00e+09]}}'
    page.route(scope_endpoint, lambda route: route.fulfill(content_type="application/json", body=partial))
    button.press("Enter")
    expect(panel.locator("dt")).to_have_text(["Partition", "End key"])
    expect(panel.locator("dd")).to_have_text(["null", "[1.00e+09]"])
    partial = json.dumps({"mrargs": {"partition": "x" * 160, "start_key": ["a  b"], "end_key": ["a b"]}})
    button.press("Enter")
    expect(panel.locator("dt")).to_have_text(["Partition", "Start key", "End key"])
    bounds = panel.locator("dd code")
    widths = []
    for i, bound in enumerate(('["a  b"]', '["a b"]'), start=1):
        code = bounds.nth(i)
        assert code.text_content() == bound
        widths.append(code.evaluate("""el => {
            const range = document.createRange();
            range.selectNodeContents(el);
            return range.getBoundingClientRect().width;
        }"""))
    assert widths[0] > widths[1] + 1, f"Collapsed scan-key spaces: {widths}"
    assert bounds.first.evaluate("el => el.getClientRects().length > 1")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # Fail the optional formatter once, entirely inside the browser.
    page.evaluate("""() => {
        const original = formatDocument;
        formatDocument = () => {
            formatDocument = original;
            throw new Error("synthetic formatter failure");
        };
    }""")
    partial = '{"index":{"name":"fixture"},"mrargs":{"end_key":[1.00e+09]}}'
    button.press("Enter")
    expect(panel.locator("#plan-status")).to_have_text("Selected index: fixture")
    expect(panel.get_by_text("Scan summary unavailable.", exact=False)).to_be_visible()
    expect(panel.get_by_role("heading", name="Planned scan")).to_have_count(0)
    panel.get_by_text("Raw plan JSON", exact=True).click()
    assert raw.text_content() == partial
    page.unroute(scope_endpoint)
    page.set_viewport_size({"width": 1160, "height": 780})

    # A plugin may accept punctuation outside the stock database naming rules.
    # The unmodified fixture server decides the outcome for this uncreated name.
    with page.expect_response(lambda r: r.url == base + "/Tenant%2FA%3Fb%23c/_all_docs?limit=31") as unusual:
        open_database("Tenant/A?b#c")
    assert unusual.value.status == 404
    expect(page.get_by_role("status")).to_contain_text("Database not found")
    page.get_by_role("link", name="DoeDB").click()
    for name in (".", ".."):
        page.get_by_label("Open a database by name").fill(name)
        page.get_by_role("button", name="Open database").click()
        assert not page.locator("#database").evaluate("input => input.validity.valid")
    page.goto(base + "/_utils/v2/?db=..")
    expect(page.get_by_role("status")).to_have_text("Invalid database name.")

    open_database("tenant/_metadata")
    expect(page.get_by_role("link", name="precision")).to_be_visible()
    with page.expect_response(lambda r: "include_docs=true" in r.url) as fetched:
        page.get_by_role("link", name="precision").click()
    raw = fetched.value.text()
    output = page.locator("#document-json")
    for number in ("9223372036854775807", "-9223372036854775808", "9007199254740993"):
        assert number in raw
        expect(output).to_contain_text(number)
    values = {"bounds": [9223372036854775807, {"low": -9223372036854775808}],
              "unsafe": 9007199254740993, "text": "9007199254740993", "s": "s1"}
    assert json.loads(output.inner_text())["numbers"] == values
    page.locator("#field").select_option(label='"numbers"')
    expect(output).to_have_text(json.dumps({"numbers": values}, indent=2))
    numeric_link = page.url
    page.reload()
    expect(page).to_have_url(numeric_link)
    expect(output).to_have_text(json.dumps({"numbers": values}, indent=2))
    page.locator("#field").select_option(label="Entire document")
    expect(output).to_contain_text('"_id"')
    page.go_back()
    expect(output).to_have_text(json.dumps({"numbers": values}, indent=2))

    # Only a single matching row and unambiguous native document metadata
    # may supply a record to the inspector and its edit controls.
    selected_url = fetched.value.url
    row = json.loads(raw)["rows"][0]
    document = json.dumps(row["doc"], ensure_ascii=False)
    assert row["value"] == {"rev": row["doc"]["_rev"]}
    rev = json.dumps(row["value"]["rev"])
    good_value = '"value":{"rev":' + rev + '},'
    def selected(value=good_value, body=document):
        return '{"rows":[{"id":"precision","key":"precision",' + value + '"doc":' + body + '}]}'

    for wire in [selected(body=document[:-1] + r',"_\u0069d":"elsewhere"}'),
                 selected(body=document[:-1] + ',"_rev":"1-other"}'),
                 selected(body=json.dumps({**row["doc"], "_id": "elsewhere"})),
                 selected(""), selected('"value":null,'), selected('"value":{"rev":"1-other"},'),
                 selected('"value":{"rev":' + rev + r',"r\u0065v":' + rev + '},'),
                 selected(body="null"), '{"rows":[{"key":"precision","error":"not_found","doc":null}]}']:
        page.route(selected_url, lambda r: r.fulfill(content_type="application/json", body=wire), times=1)
        page.reload()
        expect(page.locator("#detail-status")).to_contain_text("could not complete")
        expect(output).to_have_count(0)
        expect(page.locator("#edit-document")).to_be_hidden()
    for missing in ['{"rows":[]}', '{"rows":[{"key":"precision","error":"not_found"}]}']:
        page.route(selected_url, lambda r: r.fulfill(content_type="application/json", body=missing), times=1)
        page.reload()
        expect(page.locator("#detail-status")).to_contain_text("not found")
        expect(page.locator("#edit-document")).to_be_hidden()
    custom = selected(body=document[:-1] + ',"_access":{"rule":1,"rule":9007199254740993}}')
    page.route(selected_url, lambda r: r.fulfill(content_type="application/json", body=custom), times=1)
    page.reload()
    page.locator("#field").select_option("_access")
    expect(output).to_contain_text('"rule": 1,')
    expect(output).to_contain_text('"rule": 9007199254740993')
    page.locator("#field").select_option(label="Entire document")
    page.reload()
    expect(output).to_contain_text("9007199254740993")
    # A maintained wire fixture also exercises inputs normalized by some servers.
    duplicate_json = '{"9":1,"2":2,"x":{"3":0,"1":1,"dup":1,"dup":2},"x":4}'
    formatted = page.evaluate("wire => formatDocument(parseDocumentPage(wire))", duplicate_json)
    assert "".join(formatted.split()) == duplicate_json
    page.locator("#field").focus()
    page.keyboard.press("Tab")
    expect(output).to_be_focused()

    page.get_by_role("link", name="repeated", exact=True).click()
    expect(output).to_contain_text('"repeated"')
    ordered = json.loads(output.inner_text(), object_pairs_hook=list)
    assert [key for key, _ in ordered if key in ("9", "2")] == ["9", "2"]

    open_database("project")
    expect(page.locator("#results li")).to_have_count(30)
    listing = base + "/project/_all_docs?limit=31"
    for rows in [[{"id": "a", "key": "b"}], [{"id": "a", "key": "a"}] * 2,
                 [{"id": str(n), "key": str(n)} for n in range(32)]]:
        rows = [{**row, "value": {"rev": "1-native"}} for row in rows]
        page.route(listing, lambda r: r.fulfill(json={"rows": rows}), times=1)
        with page.expect_response(lambda response: response.url == listing) as reply:
            page.reload()
        assert reply.value.json() == {"rows": rows}
        expect(page.locator("#status")).to_contain_text("could not complete")
        expect(page.locator("#results li")).to_have_count(0)
    page.reload()
    expect(page.locator("li")).to_have_count(30)
    page.get_by_role("link", name="field-note/06").click()
    expect(page.locator("li")).to_have_count(30)
    expect(page.locator("#document-json")).to_contain_text("field-note/06")
    page.screenshot(path=evidence / "documents-desktop.png")
    page.get_by_role("link", name="Next page").click()
    expect(page.locator("li")).to_have_count(3)
    page.get_by_role("link", name="field-note/30").click()
    expect(page.locator("#document-json")).to_contain_text('"field-note/30"')
    panel = page.locator("#detail")
    rows = page.locator("#results")
    selected = page.get_by_role("link", name="field-note/30")
    expect(selected).to_have_attribute("aria-current", "page")
    expect(page.locator("li")).to_have_count(3)
    selected_url = page.url
    page.go_back()
    expect(page.locator("li")).to_have_count(3)
    expect(page.locator("#document-json")).to_have_count(0)
    page.go_forward()
    expect(page).to_have_url(selected_url)
    expect(selected).to_have_attribute("aria-current", "page")
    jump = page.get_by_role("button", name="Jump to inspector")
    page.locator("#trail a").last.focus()
    page.keyboard.press("Tab")
    sections = page.get_by_role("navigation", name="Workspace sections")
    documents = sections.get_by_role("button", name="Documents")
    expect(documents).to_be_focused()
    page.keyboard.press("Tab")
    expect(sections.get_by_role("button", name="Queries")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#query-group > h2")).to_be_focused()
    for panel_id in ("explain", "views", "designs", "indexes"):
        page.keyboard.press("Tab")
        expect(page.locator("#" + panel_id + " > summary")).to_be_focused()
    documents.press("Enter")
    expect(page.locator("#section")).to_be_focused()
    page.keyboard.press("Tab")
    expect(jump).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#detail-title")).to_be_focused()
    page.keyboard.press("Tab")
    expect(page.locator("#field")).to_be_focused()
    assert panel.bounding_box()["x"] >= rows.bounding_box()["x"] + rows.bounding_box()["width"]
    for mode in ("light", "dark"):
        page.emulate_media(color_scheme=mode)
        page.screenshot(path=evidence / f"split-{mode}.png")
    page.set_viewport_size({"width": 360, "height": 740})
    page.emulate_media(color_scheme="dark")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    assert panel.bounding_box()["y"] >= rows.bounding_box()["y"] + rows.bounding_box()["height"]
    field = page.get_by_role("combobox", name="Inspect a top-level field")
    output = page.locator("#document-json")
    whole = json.loads(output.inner_text())
    special = 'sensor/"α"&+#<tag>'
    field.focus()
    field.press("Home")
    field.press("ArrowDown")
    expect(output).to_have_text(json.dumps({"_id": whole["_id"]}, indent=2))
    field.select_option(label=json.dumps(special, ensure_ascii=False))
    expected = json.dumps({special: whole[special]}, ensure_ascii=False, indent=2)
    expect(output).to_have_text(expected)
    assert output.locator("*").count() == 0
    deep_link = page.url
    page.reload()
    expect(output).to_have_text(expected)
    expect(field).to_have_value(special)
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    page.screenshot(path=evidence / "document-mobile.png")
    field.select_option(label="Entire document")
    expect(output).to_contain_text('"_rev"')
    page.go_back()
    expect(page).to_have_url(deep_link)
    expect(output).to_have_text(expected)
    page.go_forward()
    expect(output).to_contain_text('"_rev"')
    page.goto(deep_link.split("#")[0] + "#field=missing-field")
    expect(page.get_by_role("status")).to_contain_text("Showing the entire document")
    assert json.loads(output.inner_text()) == whole
    for name, message in [("private", "does not have access"), ("empty", "has no documents"),
                          ("missing-database", "not found")]:
        open_database(name)
        expect(page.get_by_role("status")).to_contain_text(message)
    page.goto(base + "/_utils/v2/?db=private&doc=field-note%2F30")
    expect(page.locator("#detail-status")).to_contain_text("does not have access")
    expect(page.locator("#document-json")).to_have_count(0)
    expect(page.locator("#field")).to_be_hidden()
    expect(page.locator("#signin")).to_be_hidden()
    page.set_viewport_size({"width": 1160, "height": 780})
    with page.expect_response(lambda r: "/_all_dbs" in r.url) as directory:
        page.get_by_role("link", name="Classic interface").click()
    assert directory.value.status in (401, 403)
    expect(page).to_have_url(base + "/_utils/")
    page.screenshot(path=evidence / "classic.png")
    redirect = context.request.get(base + "/_utils", max_redirects=0)
    assert 300 <= redirect.status < 400
    assert redirect.headers["location"].endswith("/_utils/")
    assert not find_requests, find_requests
    browser.close()
