# DoeDB interface inventory and browser check

The existing /_utils/ entry serves Fauxton. DoeDB pins v1.3.6 in rebar.config.script. The source inventory below follows the default add-ons in settings.json.default.json at Fauxton commit 6a9f4e00e27b51ace3d7bfff022c07da4cd8f356. Only the landing and navigation flows described under verification were exercised in a browser.

| Classic feature | Source under app/addons | V2 coverage |
| --- | --- | --- |
| Session login, logout, admin creation and password changes | auth | In-place cookie sign-in preserves the database, page, document and field URL. Classic sign-in is also available. |
| Database directory, paging, jump by name, metadata, create, delete and partitioned databases | databases | Server directory, key-based paging and direct open |
| Document lists, global and partition navigation, JSON editor, create, copy, delete, attachment handling and revision browser | documents | Global list, paging, read-only JSON, top-level field inspection and revision |
| Changes feed and design document metadata | documents/routes-documents.js | Classic |
| Create, edit and query map/reduce views | documents/routes-index-editor.js | Classic |
| Mango selectors, index creation and find | documents/routes-mango.js | Read-only Explain query for signed-in members of an accessible database |
| Search index creation, editing and search queries | search | Classic |
| Database security roles, members and administrators | permissions | Classic |
| Replication form, jobs and status | replication | Classic |
| Active task list and task details | activetasks | Classic |
| Single-node and cluster setup | setup | Classic |
| Membership, per-node configuration and CORS | cluster, config, cors | Classic |
| Installation checks | verifyinstall | Classic |
| Documentation and news | documentation, news | Classic |
| Navigation, notifications, API links and shared controls | fauxton, components | Classic link, native links and status messages |

## Ordinary-account landing

Fauxton's databases/routes.js maps the empty route and index.html to allDatabases with the fx_loggedIn role. databases/actions.js init starts loading, reads the global list, then populates rows and fetches details. An error in that first read rejects the promise before the rows update. chttpd_auth_request.erl makes directory access administrator-only by default. Database membership can independently allow a named database's documents. The browser test checks the denied directory response after classic login. V2 labels this denial and leaves the direct-open form usable. A successful directory lists names returned by the server, without asserting membership.

## Verification

After a Fauxton-enabled build, open /_utils/v2/. The additive assets are copied by make fauxton. The browser check uses an isolated server with default directory permissions and a non-admin account. Give this account membership in project and empty. Restrict private to another named account. Keep missing-database absent. Seed project with exactly 33 documents named field-note/00 through field-note/32. On field-note/30, include a top-level key named `sensor/"α"&+#<tag>` with a nested object containing a literal markup-like string and a newline. Field selection is recorded in the URL fragment for reload and history navigation. Install Python Playwright in the test environment and select Chromium with CHROMIUM if using a system installation.

```sh
DOE_TEST_URL=http://127.0.0.1:15984 DOE_SCREENSHOTS=/tmp/doedb-screens \
DOE_TEST_USER=reader DOE_TEST_PASSWORD="$fixture_password" CHROMIUM=/usr/bin/chromium \
python test/doedb-v2/browser.py
```

The test enters as a guest, signs in using the classic form, returns to V2, opens a known database, pages to a slash-containing document ID and reads its JSON. It checks narrow dark-mode overflow, denied access, empty and missing databases, and the original classic entry. Screenshots go to DOE_SCREENSHOTS.


The precision check uses a member-readable database named `tenant/_metadata`.
Create document `precision` with this body using a client that preserves 64-bit integers:

```json
{"numbers":{"bounds":[9223372036854775807,{"low":-9223372036854775808}],"unsafe":9007199254740993,"text":"9007199254740993","s":"s1"}}
```

The optional one-time code uses the server's cookie-session TOTP contract. For the
browser test, provision a second ordinary member of project with default TOTP
parameters and supply DOE_TOTP_USER, DOE_TOTP_PASSWORD and DOE_TOTP_KEY (Base32).
Keep the fixture secrets outside the checkout.

With server-wide `require_valid_user`, the server can require authentication
before it serves V2 HTML, CSS or JavaScript. In that configuration the guest form
can only render after the server permits the static asset request.

In `tenant/_metadata`, also PUT a document named `repeated` using the raw JSON
body `{"9":1,"2":2,"x":{"3":0,"1":1,"dup":1,"dup":2},"x":4}`.
The test checks integer-like field order in the served document. A separate
formatter fixture covers both levels of repeated names even if ingestion
normalizes them. Selecting a repeated field shows every occurrence returned
by the server.

The Explain query browser check compares the posted text and raw response, including a 64-bit integer, exercises planner summary variants, and checks denial on an unrelated database. It captures a 360 px dark panel and a desktop light panel.

For the same-name planner fixture, grant the ordinary reader membership in
`plan-pair`. As the fixture administrator, POST to `/plan-pair/_index` with
`{"ddoc":"alpha","name":"by-reading","index":{"fields":["reading"]}}`, then
repeat with `"ddoc":"beta"`. The database needs no sample documents.

For the scan fixture, create `scope-fixture?partitioned=true`, grant the ordinary
reader membership, and POST `{"index":{"fields":["reading"]},"name":"by-reading"}`
to its `_index` endpoint. No documents are required. The browser requests a
descending plan for the north partition and checks the reported bounds.
