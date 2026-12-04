"""Read-only browser smoke test. See README.md for the disposable fixture."""
import base64
import hmac
import json
import time
import os
from pathlib import Path
from urllib.parse import parse_qs, urlencode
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
    expect(page.locator("li")).to_have_count(30)
    page.get_by_role("link", name="field-note/06").click()
    expect(page.locator("li")).to_have_count(30)
    expect(page.locator("pre")).to_contain_text("field-note/06")
    page.screenshot(path=evidence / "documents-desktop.png")
    page.get_by_role("link", name="Next page").click()
    expect(page.locator("li")).to_have_count(3)
    page.get_by_role("link", name="field-note/30").click()
    expect(page.locator("pre")).to_contain_text('"field-note/30"')
    panel = page.locator("#detail")
    rows = page.locator("#results")
    selected = page.get_by_role("link", name="field-note/30")
    expect(selected).to_have_attribute("aria-current", "page")
    expect(page.locator("li")).to_have_count(3)
    selected_url = page.url
    page.go_back()
    expect(page.locator("li")).to_have_count(3)
    expect(page.locator("pre")).to_have_count(0)
    page.go_forward()
    expect(page).to_have_url(selected_url)
    expect(selected).to_have_attribute("aria-current", "page")
    jump = page.get_by_role("button", name="Jump to inspector")
    page.locator("#trail a").last.focus()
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
    browser.close()
