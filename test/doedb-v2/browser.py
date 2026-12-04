"""Read-only browser smoke test. See README.md for the disposable fixture."""
import json
import os
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

base = os.environ["DOE_TEST_URL"].rstrip("/")
evidence = Path(os.environ["DOE_SCREENSHOTS"])
evidence.mkdir(parents=True, exist_ok=True)
with sync_playwright() as runtime:
    browser = runtime.chromium.launch(executable_path=os.getenv("CHROMIUM"))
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
    page.screenshot(path=evidence / "directory.png")

    def open_database(name):
        page.get_by_role("link", name="DoeDB").click()
        page.get_by_label("Open a database by name").fill(name)
        page.get_by_role("button", name="Open database").click()

    open_database("project")
    expect(page.locator("li")).to_have_count(30)
    page.get_by_role("link", name="Next page").click()
    expect(page.locator("li")).to_have_count(3)
    page.get_by_role("link", name="field-note/30").click()
    expect(page.locator("pre")).to_contain_text('"field-note/30"')
    page.set_viewport_size({"width": 360, "height": 740})
    page.emulate_media(color_scheme="dark")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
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
    page.set_viewport_size({"width": 1160, "height": 780})
    with page.expect_response(lambda r: "/_all_dbs" in r.url) as directory:
        page.get_by_role("link", name="Classic interface").click()
    assert directory.value.status in (401, 403)
    expect(page).to_have_url(base + "/_utils/")
    page.screenshot(path=evidence / "classic.png")
    browser.close()
