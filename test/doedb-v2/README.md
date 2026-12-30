# DoeDB interface inventory and browser check

The existing /_utils/ entry serves Fauxton. DoeDB pins v1.3.6 in rebar.config.script. The source inventory below follows the default add-ons in settings.json.default.json at Fauxton commit 6a9f4e00e27b51ace3d7bfff022c07da4cd8f356. The V2 coverage column describes the shipped controls. The local Chromium suites exercise the flows documented below.

| Classic feature | Source under app/addons | V2 coverage |
| --- | --- | --- |
| Session login, logout, admin creation and password changes | auth | In-place cookie sign-in, current identity/roles, authentication method and verified cookie sign-out with return to the same workspace URL. |
| Database directory, paging, jump by name, metadata, create, delete and partitioned databases | databases | Server directory, key-based paging, known-name open, on-demand type and document count, and confirmed ordinary or partitioned database creation. Inspect storage and request database or named design view compaction. Use classic for deletion and view cleanup. |
| Document lists, global and partition navigation, JSON editor, create, copy, delete, attachment handling and revision browser | documents | Global and named-partition lists, paging, exact JSON/field inspection, bounded nested exploration, create, same-database copy, revision-checked edit and confirmed delete, and revision-scoped attachment inspection, download and changes on ordinary documents |
| Changes feed and design document metadata | documents/routes-documents.js | On-demand database changes pages and revision-specific design document inspection. Use classic for its changes-feed filters. |
| Create, edit, remove and query map/reduce views | documents/routes-index-editor.js | Discover and run existing global or partition-local views. Create or edit a JavaScript map and optional built-in reduce, or review removal of one saved view. |
| Mango selectors, index creation and find | documents/routes-mango.js | Run and explain Mango queries in accessible databases. Inspect native indexes and create a JSON index. Use classic for other index management. |
| Search index creation, editing and search queries | search | Classic |
| Database security roles, members and administrators | permissions | Inspect native administrator and member lists and the raw object. Change permissions in classic. |
| Replication form, jobs and status | replication | Server administrator summary of scheduled jobs and sampled local states. V2 also offers manually paged, privacy-limited individual job snapshots. Creation, cancellation and identifying details are in classic. |
| Active tasks | activetasks | V2 administrator snapshot of indexing and compaction, counts for replication and other types. Classic offers additional task details. |
| Single-node and cluster setup | setup | Classic |
| Membership, per-node configuration and CORS | cluster, config, cors | Classic |
| Installation checks | verifyinstall | Classic |
| Documentation and news | documentation, news | Classic |
| Navigation, notifications, API links and shared controls | fauxton, components | Classic link, native links and status messages |

## Remaining parity priorities

1. Account and database permission management. V2 supports database permission inspection. Server administrators can list ordinary accounts, inspect their stored roles and create accounts on supported standalone installations. Editing database security, changing existing roles and changing passwords remain gaps.
2. Document and query workflows. V2 covers ordinary document CRUD, Mango find/explain, JSON index creation, partition browsing and named views in either scope. V2 compares reported revision bodies and attachment stubs. Use classic for conflict resolution, custom reducers and broader design-document editing.
3. Server operations. Replication management, view cleanup, cluster setup/configuration and CORS remain classic workflows.

## Database changes

On the signed-in database-wide document list, open **Database changes** and choose **Read first page**. Each request reads up to 20 native main-only change rows. Continue from the exact server checkpoint or restart at the beginning. Pending is the server’s estimate at that read. A live link opens the current document. Changes can be coalesced, and pages read at different times do not form a historical snapshot. The panel does not poll, fetch bodies or query the time-sequence index.

A database-wide feed can include documents from every partition. Exit a named partition explicitly to use this panel. The server checks database membership when it receives each feed request. A standalone additional-reader grant does not grant feed access. V2 compares the session name and set of roles before the request and after reading the response. A role change closes the workspace and requires a fresh load. These separate requests cannot detect every intervening database membership change. A subsequent native denial clears the feed. Closing or hiding the workspace clears the page and checkpoint. V2 rejects incomplete or ambiguous pages and responses over 256 KiB. Use classic for additional feed controls.

Run `python test/doedb-v2/changes.py` on the disposable standalone browser fixture.

## Database maintenance

Open **Database maintenance** on the database-wide document list. Select database files or enter a design name, then choose **Refresh storage status**. The panel reads the native database report and, for a design, its `_info` report. File, active and uncompressed byte counts and the running/idle status describe the selected target. Partition workspaces have no maintenance controls.

When the report shows idle, **Review compaction** names the target and **Confirm compaction** sends one native POST. The server checks administrator access. Database compaction can discard old revision bodies. Review and confirmation each require the native decimal-string shard timestamp and, for a design, the view signature. The native fallback `"0"` permits storage inspection only. These values cannot uniquely identify a database incarnation or exclude concurrent changes. The server addresses the current database or design by name.

HTTP 202 with the single native member `{"ok":true}` acknowledges a request. A malformed or ambiguous body leaves the request unconfirmed. The endpoint returns no job ID. A fresh snapshot can show compaction running or idle, but cannot attribute completion to a particular request. An ambiguous response leaves a receipt scoped to the caller, database and browser tab. Refresh and acknowledge the observed status before starting a new review. V2 never automatically repeats the request. The panel uses database-scoped information and does not request server-wide tasks.

Run `python test/doedb-v2/maintenance.py` with the disposable administrator, ordinary member, URL, Chromium and screenshot environment used by the database suite.

## Database permissions

On a signed-in database document list, expand **Database permissions** and choose **Read permissions**. V2 fetches the native security object and rechecks the signed-in account before displaying its administrator and member lists. The response is a snapshot. Another administrator can change the object or replace the database while a read is in flight. Expand the raw JSON for custom fields, legacy layouts and exact numeric values. Null or malformed standard fields display as raw JSON without a list summary. A new read, closing the panel or hiding the page clears the displayed object.

Security changes remain in classic. The native capability report identifies supported application routes but has no security-edit operation or database incarnation identifier. The clustered database report derives `instance_start_time` from a shard suffix with one-second precision. A replacement database can have the same name, layout, timestamp and security object. A reviewed editor would need a reliable incarnation identifier and an explicit eligibility signal for this operation. The native whole-object PUT also has no revision precondition for concurrent changes.

The disposable Chromium check `python test/doedb-v2/security.py` uses the same test URL, member, administrator and screenshot environment as the database creation suite.

## Create a database

At the signed-in directory, choose **Create database**, enter an application name, select the type and review the exact name and type before confirming. Only partitioned requests send a partition option. The native endpoint checks server administrator access. Known-name navigation remains available when the directory is restricted. Open **Database details** on a database's document list for its current type and count when reported.

A pending request records the application name in this tab’s session storage for the signed-in account. After HTTP 202, 409, 412 or a lost acknowledgement, **Check current database** performs a fresh read before another request. Finding a database does not prove which request created it. A 404 only describes that read. The prior request can still be in flight. V2 verifies the current account after reading before clearing its pending receipt. Session checks and database requests are separate HTTP requests. A cookie can change between them.

Run `python test/doedb-v2/databases.py` with the same disposable administrator, ordinary member, URL, Chromium and screenshots environment as the document write suite. The suite compares the persisted shard and replica counts with a direct native PUT that uses the same server defaults. To exercise a nondefault shard count on one disposable node, configure `[cluster]` with `q = 4` and `n = 1`.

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

## Document writes

On a signed-in database page, choose **New document** or open a document and
choose **Edit document**. Leave the ID blank for an automatic ID. To generate
an ID inside a partition, enter its prefix ending in a colon and choose
**Generate ID**. The JSON editor accepts a user-field object. It sends numbers
as typed, retains attachment stubs, and submits the revision shown in the
editor for updates and deletes. Deletion marks the displayed revision branch as deleted. Other live revisions and their attachments can remain. The inspector reloads to show the current winner, if any. A write with an unknown outcome locks the draft and offers a fresh server read.
After a stale revision, the editor keeps the draft available to copy and opens
the current document in a separate tab for comparison. Closing a stale or unconfirmed draft reloads its document. The server decides
whether to accept each request. Use classic for larger attachment transfers, system
and design documents, or additional reserved metadata.

Run the write test on a disposable single-node instance with the same ordinary
account as above and a server administrator supplied through the environment.
The test creates disposable ordinary, replication source and partitioned databases
and removes them on exit. Two one-shot replications of a single synthetic document
produce independent live revisions. If the server runs in a container, set
`DOE_REPLICATION_URL` to its own reachable origin (for example,
`http://127.0.0.1:5984` inside the container). The test also revokes membership
with an open editor and checks server denial for both save and delete.

```sh
DOE_ADMIN_USER=admin DOE_ADMIN_PASSWORD="$admin_password" \
DOE_TEST_URL=http://127.0.0.1:15984 DOE_SCREENSHOTS=/tmp/doedb-screens \
DOE_TEST_USER=reader DOE_TEST_PASSWORD="$fixture_password" CHROMIUM=/usr/bin/chromium \
python test/doedb-v2/crud.py
```

## Mango execution

Open **Query documents** on a signed-in database page. **Run query** sends the
editor text to that database’s native `_find` endpoint. **Explain query**
requests only its proposed plan. Results include inspector links when the
returned projection contains an ID. Use **Next results page** to continue with
the returned bookmark. Editing the query or closing the panel clears the page.
For bookmark paging, omit a nonzero `skip` to avoid skipping rows on each page.
Mango plans each page independently. A bookmark records a position in the scan.
Document changes can shift rows across that position. Even with identical documents,
an index or plan change can repeat or skip matches. A requested index can fall back
to another index. If documents, indexes or the selected plan change, choose
**Restart query** to run the original editor text from the beginning. If the editor
contains a pasted bookmark, remove it first and choose **Run query**.

For measured statistics, add `"execution_stats": true` to the query and choose **Run query**.
Each Find page can report index keys, documents and quorum documents examined, results
returned, and server execution time in milliseconds. Values retain their exact wire spelling.
A missing field is marked **Not reported**. An ambiguous or unsupported statistics object
leaves the matching documents available with a notice. An ambiguous top-level response
invalidates the page. Counts describe this request only and do not establish a covering
index or the selected plan. Explain makes a separate request for a proposed plan.
Run `python test/doedb-v2/find_stats.py` on the same disposable fixture to check the
two-shard global and partition paths and the correspondence to the native response.

With the same disposable instance, credentials and environment as the CRUD
test above, run `python test/doedb-v2/find.py`. It creates and removes a database
and checks member and administrator queries, pagination across equal index keys,
exact numeric values, projections, error handling and membership revocation.

On a disposable standalone DoeDB node, set `DOE_TEST_ADDITIONAL_READER=1`
to exercise a shard-bound document reader. After removing ordinary membership,
the test checks that the next query page is denied, earlier matches clear,
and the reader can reopen a document. An attempted edit must return 403 and
leave the stored revision and content intact. The fixture removes its temporary grant.

## Named views

On a signed-in database page, open **Named views** and choose **Discover views**.
V2 lists map/reduce views from 30 design documents at a time. Use **Next design
documents** to see the next batch and **Discover views** to return to the first.
Choose map rows, or a total or grouped result when the view defines a reducer.
Leave the key blank to read all keys within the row limit, or enter an exact JSON
key, including `null`. Choose **Key range** to supply either or both JSON bounds.
Ascending traverses lower to higher keys. For descending, enter the higher start
and lower end. **Include the end key** controls all emissions at that key.
V2 validates JSON locally and sends each active key as typed. Each map or grouped page uses an explicit GET with a native offset and a limit of 51.
V2 validates every row, shows the first 50, and offers the next page when the server
returns a lookahead row. **Raw view response** includes that extra row when present.
Previous and next pages reuse the submitted key text, direction, view and scope.
**Run view** restarts at offset zero. Changes to documents or the index between reads
can cause omissions or repeats. Duplicate emissions remain separate. Native skip
can scan preceding rows. V2 caps the offset at 950 (20 pages), and a narrower
key range can be run separately. A total reduction requests one row. Returned row
counts do not measure index construction cost or give a total match count.
Editing a bound or choosing **Cancel read** discards the
pending browser response. Native authorization applies to each read; a subsequent
denial clears results and filters. V2 checks caller and session roles before and
after reads. Database membership can change independently between requests.
The database-wide workspace also lists partition-local views. Explicit
partition-local definitions are labeled. A design that omits the setting inherits
the database default. Choose a partition under Database details to run local views. Server permissions apply
to discovery and execution.

From the database workspace, choose **Manage selected view**, or open **Manage a named view** and read the exact design and view names. The native PUT creates a new design after a missing read or updates the displayed revision, retaining siblings, metadata, partition options and JSON numeric tokens. New designs inherit the database partition setting. A design change applies across the database, so the management panel is available only outside a partition. A reducer-only change preserves the map’s original line endings. Changing the map text submits the textarea’s LF line endings to the native JavaScript view engine. V2 offers no reduce or the built-ins `_sum`, `_count` and `_stats`. The design limit is 256 KiB and the map limit is 16,384 UTF-16 code units. Use classic for other languages, custom reducers, editing maps in attached designs, conflicting revisions, duplicate properties, unsupported target shapes and whole-design deletion.

To remove one existing saved view, read its target and choose **Review removal…**. Check the database, design, view and exact revision before **Confirm view removal**. Unsaved map or reduce edits must be saved or discarded first. V2 rereads the live design with conflict metadata and submits one native revision-checked PUT. It removes just the selected member, retaining the design document, its other fields and view libraries. The last named view can leave an empty `views` object. Native attachment stubs stay in the body; V2 does not fetch attachment bytes. Design administration is enforced by the server. Ordinary-document capability hints do not grant design operations. A changed revision or visible conflicting leaf stops the removal. A conflict introduced by replication after the fresh read is subject to native revision semantics: those separate requests cannot lock all branches. A lost acknowledgement requires a fresh target read and explicit review; an absent view describes current state only.

Run `python test/doedb-v2/remove_view.py` on the disposable browser fixture to verify single-view removal, sibling and attachment preservation, native denial and recovery.

Review the destination, revision, scope, map and reduce before confirming. The server checks the actual caller. A stale revision requires a fresh read. An ambiguous response retains the design and view names for this account, database and tab. Read the target, compare the server definition with the draft and explicitly accept it before preparing another write. A missing response during reconciliation cannot rule out an in-flight write. Session checks and the write are separate HTTP requests. The revision refers to the loaded winning document; other conflict leaves may change independently. `python test/doedb-v2/view_editor.py` exercises this workflow on disposable databases.

Run `python test/doedb-v2/views.py` with the same disposable credentials and
screenshot directory as the Mango suite. Set `DOE_TEST_ADDITIONAL_READER=1`
on a standalone node to include its document-only reader grant. Run
`python test/doedb-v2/view_ranges.py` for two-shard range and cancellation coverage and
`python test/doedb-v2/view_pages.py` for native live offset pages and the lookahead.

## Mango indexes

Open **Mango indexes** on a signed-in database page to read the native inventory.
Expand a design/name/type entry for its definition, or inspect the complete raw
response. Creation accepts a native JSON index object with a fields array and
optional name, JSON type and partitioned flag. Mango derives the design document from the
request. The same request can reuse an index or update an edited definition at
that automatic identity. Review the exact request and confirm to submit it once. The server
enforces access. After a response, V2 reloads the inventory. If the outcome is
unknown, inspect a fresh inventory and acknowledge it before submitting again.
A per-database flag in this tab survives navigation and reload. It contains
no credentials or request body. Use classic
for deletion or working in a specific design document.

Run `python test/doedb-v2/indexes.py` with the disposable browser fixture settings.

## Existing document editing hints

On a signed-in, ordinary document inspector, V2 checks the v1 capability report
for that database and document ID. An explicit `document_submission: "not_admitted"`
opens a read-only draft in **Review document**. An explicit `"admitted"` hint
offers **Edit document**. Unknown schemas, custom routes and unavailable reports
keep the existing edit workflow after V2 verifies the current caller. An
unverified or changed session requires reloading the document. Every submitted change still requires native
authorization and validation. The report does not describe deletion, creation,
Mango or views. An actual denied edit or deletion keeps the draft available to
copy and requires a fresh document review. Hints are transient and refreshed
when the tab becomes visible again.

Opening a document editor and confirming a create, save or deletion rechecks
the signed-in name from the original workspace. A failed check or a different
caller stops the action and requires a fresh load. The session check and write
are separate HTTP requests. A cookie can still change between them, and the
server authorizes the write with the credentials it actually receives.

## Ordinary document attachments

Open a signed-in document and expand **Attachments** to read the current revision and inspect native filenames, media types, byte counts and digests. The JSON inspector also shows the original stubs. Download saves a binary file without previewing its content. Transfers are limited to 8 MiB and the reader checks the decoded byte count while receiving the file.

Choose a local file to upload under its name, or select an existing attachment to replace it. Removal applies to that named attachment on the reviewed revision. Confirm the database, document, revision, target name and source file before sending. Native attachment requests preserve other attachments and document fields. All submitted changes require a signed-in caller and the server checks each request. The session preflight and mutation are separate HTTP requests. Controls describe available requests and do not determine authorization.

A stale revision, denied request, timeout or ambiguous acknowledgement requires a fresh document read. The tab keeps a per-caller, per-document pending marker without file contents. Review the refreshed list before another change. The client never resends a mutation automatically. Use classic for larger transfers and revision-tree management.

Run the disposable Chromium fixture with `python test/doedb-v2/attachments.py` using the same environment as the document CRUD suite and the standalone additional-reader grant fixture.


## Revisions and conflicts

On a signed-in ordinary document with a live winner, expand **Revisions and conflicts**. The native document GET reports the winner, live and deleted conflict leaves, and the winner’s available/deleted/missing history. The list is limited to 64 unique revisions, with leaves first. Missing history may have been compacted or never received. A 404 on a selected body cannot identify the cause.

Select two distinct revisions and choose **Compare revisions**. Whole response preserves each native JSON text. The field selector compares up to 128 top-level entries by name and occurrence, including attachment stubs, ordering within nested objects, and exact numeric tokens. Attachment bytes are never requested. Each response is limited to 256 KiB decoded. Closing or hiding the panel clears its data. A read rechecks the signed-in account and comparison rechecks the winner and reported revision list. A snapshot can change after that check. Use classic for conflict resolution and fully deleted documents.

Run `python test/doedb-v2/revisions.py` against a disposable release with the same environment as the attachment suite.

## Partition workspace

From a document list, open **Database details**. When the server reports a partitioned database, enter a known partition ID. V2 does not enumerate partition names. The native ID is a nonempty UTF-8 prefix before the first colon in a document ID and cannot start with an underscore. V2 also excludes control characters and standalone dot segments for URL safety. Use **All database documents** to leave the scope.

The partition workspace reads the native partition metadata and up to 30 document IDs per page, with one lookahead ID for continuation. A valid unused partition returns an empty page. The scoped document and field inspector preserve the partition and list cursor on return. Revision comparisons use the native document endpoint for the selected complete ID. Editing and attachment operations remain in the database-wide workspace.

Mango Find, Explain and named-view execution use only the selected partition endpoint. Include an explicit integer limit from 1 to 50 for Find. Each query keeps the original JSON text and existing bookmark rules. Named-view discovery reads design definitions at database scope and skips explicitly global views. Scoped execution preserves duplicate rows and displays up to 50 rows per page. Partition and revision reads recheck the signed-in account. If a check fails after the workspace opens, V2 clears the snapshot and cancels pending reads. Hiding the page also clears it. If the initial session check fails, sign in on the same URL or reload to try again. An additional document-reader grant does not authorize partition navigation.

Run `python test/doedb-v2/partitions.py` with the release, credentials and screenshot environment used by the revisions suite.

## Account and session

Choose **Account** to open a fresh session-only page at the current workspace URL. V2 asks before discarding edited text. The page shows the current name, roles and authentication handler reported by the server. **Clear this browser’s session cookie** rechecks the reviewed name, sends one native `DELETE /_session` and checks `GET /_session` again. A reload or history traversal can check the session but cannot repeat the delete. A verified guest can sign in at the same database/document/partition URL. Basic, proxy or other credentials can continue to authenticate a request after the cookie is cleared.

V2 tabs notify each other to recheck after an in-app session change. A resumed workspace also verifies its caller. A stale workspace with edited text offers read-only copying after the original caller is verified again. Initial session checks and workspace restoration keep the workspace covered while the caller is being checked. If the browser retains the page in its back/forward cache, edited query and view-key text can be copied after the original caller is verified. This works for global and partition routes. Recovery text is transient and browser eviction or a full reload discards it. A submitted document change may commit even after the page is hidden or the session changes. A retired workspace discards its completion, including navigation and deletion messages. Reopen the document under the intended account to check the server revision before another change. A caller check and a subsequent request are separate operations; the server acts on the actual request credentials.

V2 does not read user documents or node configuration for the account page. Native session GET names the configured authentication database when configured. Native user password changes replace a revisioned user document and hash a submitted password on the server (`couch_users_db:before_doc_update/3`). A correct replacement must preserve roles, other document fields and credential settings such as TOTP. Administrator credentials can instead be node configuration; classic manages administrators per node. A proxy may use an external credential store. Credential changes, user creation and role management remain outside this V2 panel.

Run `python test/doedb-v2/account.py` with the existing disposable release credentials and screenshot directory.


Protected workspace requests check the entry account immediately before the native request and after reading its response body. This applies to directory and document reads, both query scopes, design and index lists, revision and attachment reads, permissions, and mutations. A changed or unverifiable caller retires the workspace. Choose **Return to workspace** for a fresh load. Index creation records a per-tab receipt for the database and submitting account immediately before POST. If the acknowledgement arrives under another account, the original account can read its inventory and acknowledge the pending outcome. Older unowned pending flags still require explicit review. These checks compare native session names. Separate HTTP requests cannot bind a cookie atomically, detect an intervening switch away and back to the same name, or replace server authorization.

## Ordinary accounts

On the database landing page, a named server administrator can open **Ordinary accounts**. The directory reads only IDs in the user-document prefix, 20 per page plus one lookahead, without requesting document bodies. Refresh starts at the beginning. Changes between pages can affect the list.

V2 checks the native session, the single-node membership report, and both native ports’ authentication database settings. When the clustered-port setting is absent from the session, V2 accepts the fork’s built-in default only after matching its specific missing-configuration response and checking the node-local setting. This panel supports cookie or Basic authentication and the canonical `_users` database. The session read is limited to 256 KiB decoded and rejects repeated JSON members, including escaped spellings of the same key. When present, session info must be an object, its method and database must be strings, and its handler list must contain strings. Native user-role arrays can contain repeated strings. The two membership lists must contain the same single name, in supported Erlang name@host form, and match the local node’s own reported name. Other configurations use classic. Native `couch_server:maybe_add_sys_db_callbacks/2` recognizes the `_users` suffix independently of the configurable suffix. `couch_users_db:before_doc_update/3` handles password storage. Classic's administrator form instead sets node configuration.

In a secure browser context, select a name to inspect the account ID, revision and stored role strings. A single explicit `POST /_users/_find` selects one exact ID and requests only `_id`, `_rev`, `name`, `type` and `roles`, plus native `_conflicts` metadata to withhold conflicted accounts. The directory checks the native local configuration and configured administrator name before and after the read. A snapshot can age between requests. The inspector preserves native role order and duplicates. Unsupported records and lists over 64 roles are withheld.

Role editing remains outside this panel. Native document PUT replaces the record. A revision check prevents a stale overwrite but cannot preserve omitted credential fields. A browser-based full-record rewrite would need to handle password verifiers, custom secrets and potentially the reusable TOTP key. The role inspector requests a native field projection and performs no document writes.

In a secure browser context, choose **New ordinary account**, review the exact name and initial application roles, enter a password, and confirm. V2 checks the target document and configured administrator name with HEAD. It sends one new user document with no revision and never writes node configuration. The server checks each request. The checks and write are separate requests, so a simultaneous account, topology or configuration change cannot be ruled out. Hiding or closing the panel clears the password. No password is included in a URL, draft, receipt or directory response.

An uncertain or non-successful submission keeps a tab-local receipt containing the submitting account, database and target name. Check the current document's existence and acknowledge the observation before another creation. Existence cannot establish who created it, which credentials work, or whether an earlier request is still pending. Use classic or your administrator's native tools for existing account changes, external identity providers and clustered installations.

Run `python test/doedb-v2/users.py` with the disposable release and standalone reader fixtures used by the maintenance suite.

### Signed proxy member profile

On this fork, a listener configured with the proxy authentication handler returns generic 404 for database and document capability reports, including for cookie and Basic callers on that listener. A verified member can still open a known database and submit ordinary document changes. V2 displays the unavailable hint and the native endpoint decides each request. The ordinary-account directory supports cookie and Basic administrators only.

Run `python test/doedb-v2/proxy.py` on a dedicated loopback release with cookie, signed proxy and default handlers in that order, administrator-only database catalog, and the existing test administrator environment. Supply a synthetic nonadministrator name, application role and valid disposable proxy token via `DOE_TEST_PROXY_USER`, `DOE_TEST_PROXY_ROLE` and `DOE_TEST_PROXY_TOKEN`. Use a separately provisioned disposable administrator identity and token in `DOE_TEST_PROXY_ADMIN_USER` and `DOE_TEST_PROXY_ADMIN_TOKEN`. Use only test credentials supplied by the trusted fixture. The harness requires an explicit signed configuration under `chttpd_auth` and checks the session with a malformed token for each identity before testing writes. The signed administrator can expand the ordinary-account panel to see its unsupported-profile message. Its directory data and controls stay unavailable. This regression checks capability 404s with Basic and signed proxy requests. Cookie CRUD remains covered by the standard profile suite. The harness verifies that the member cannot create the database and that the signed administrator can. It sends fixture identities only to the loopback origin and refuses redirects. With the resulting private one-shard database, it tests permission inspection and document CRUD, then revokes and restores membership and cleans up the database. It does not require a real proxy or a local user document for the external identity. Keep the standard security and CRUD suites on the cookie/Basic listener to exercise their positive capability assertions.

## Replication status

On the landing page a named server administrator can expand **Replication status** and choose **Refresh status**. The scheduler count uses GET `/_scheduler/jobs?limit=0`: its total covers responding nodes, and its job page is empty. Running, pending and crashed counts come from the local node’s replicator job gauges. The two reads are separate snapshots. A refresh requests an empty job page, although this native scheduler still collects and sorts jobs on the server to calculate its total. V2 does not poll. An unknown gauge stays unknown, and an empty scheduler does not establish that earlier replications succeeded.

This fork requires native server administration for the scheduler routes. Owning a replication or having database read access does not grant access to them. Scheduler document and job rows contain endpoints and diagnostics and the native list handlers do not implement a safe field projection. The aggregate panel requests zero job rows. Individual replication jobs is a separate opt-in read. Classic remains available for identifying and managing jobs.

Run `python test/doedb-v2/replication.py` against an isolated loopback release with the standard test administrator, ordinary member, disposable `_replicator` database and Chromium environment.

## Nested JSON explorer

Below the document JSON, open **Explore nested JSON** and choose **Open object** or **Open array**. The path shows your location. **Up one level** returns to the entry you opened. Selecting a top-level field, including a field URL, scopes the explorer to that selection and keeps its repeated occurrences. Exploration uses the already loaded record. It sends no requests, writes no data and leaves history and raw JSON controls alone.

The explorer displays 16 entries at a time, up to the first 256 per container and 16 container levels. Repeated names within those entries have occurrence numbers. Long names and strings have labeled previews. The complete formatted JSON remains above the panel. Selections over 262,144 UTF-16 code units of formatted JSON use that existing view only. This bounds additional exploration work after the existing inspector has loaded and formatted the document. Closing clears the path. Hiding or leaving the workspace expires the explorer snapshot; reload to explore a fresh copy after return. Offline navigation cannot detect a membership or cookie change until the workspace next verifies access.

Run `python test/doedb-v2/explorer.py` with the disposable standalone browser fixture.

### Copy an ordinary document

Open the document in the database-wide workspace, expand **Copy document**, enter a destination ID, then review and confirm. The fork copies the selected revision and its attachments with native COPY. The UI supplies the exact source revision and an encoded destination ID without a destination revision. A live destination conflicts. A deleted ID can be reused. The source stays unchanged and the destination has its own history. V2 requires standard document submission hints on both IDs; the server authorizes the actual request. Other configurations can use classic. For IDs containing a colon, V2 requires the same prefix even in an unpartitioned database. The partition-scoped browser remains read-only.

The source must still be current when rechecked. Caller, roles, and current revision checks are separate HTTP observations. A subsequent source change cannot redirect the COPY to a different revision. An uncertain response keeps a tab-local receipt for that caller and database. Reopen Copy, read the destination, and acknowledge the observation. A current document cannot establish authorship; a missing document cannot rule out an in-flight request. Neither observation resubmits the copy.

## Locate a document

On a database or partition document list, enter a full, case-sensitive document ID and choose **Open exact ID**, or enter its beginning and choose **List by prefix**. Include the partition prefix on a scoped page. Typing sends no request. Prefix pages use the native UTF-8 ID range with at most 30 displayed rows and one lookahead. The current prefix, page cursor and partition appear in the URL and survive opening a result and returning to the list. **Show all documents in this scope** clears the filter. This searches IDs only; use Mango to query document fields. Local documents are outside the native all-documents index.

## Active tasks

On the database landing page a verified named server administrator can open **Active tasks** and choose **Refresh tasks**. Each refresh issues one GET to `/_active_tasks`. Opening the panel never starts polling. The native collector queries visible nodes and the receiving node, and omits failed node replies. An empty snapshot means the responding nodes reported no tasks at the time sampled. It cannot establish job completion.

The endpoint has no native field projection, so the administrator's browser receives the full response. V2 checks its JSON shape, then renders a fixed set of indexing and compaction fields. Physical database shard names can appear. Replication and unknown task types contribute counts only. Progress and change counters come from the snapshot; counters retain their native integer text. PIDs, arbitrary messages, endpoints and raw JSON are excluded. Supported responses contain at most 200 task rows and 256 KiB of decoded UTF-8. Unsupported metadata, oversized responses, denial and canceled reads clear the whole result. Use the classic links for additional details. Canceling discards the client snapshot; native collection may already have run.

Run `python test/doedb-v2/active_tasks.py` on a disposable native fixture using the standard Chromium settings.

### Export selected document revisions

On the database or partition document list, open **Export selected documents**, check up to eight ordinary documents on the current page, and choose **Download selected JSON**. Each checkbox shows the exact revision it represents. The export uses a single scoped, read-only native `POST _all_docs?include_docs=true` with only those keys. The UI checks every returned ID, revision and attachment stub, and saves one JSON array. Numeric tokens and repeated user fields are preserved. Attachment bodies, special IDs, user account IDs, hidden pages and the pagination lookahead are excluded. The complete response must fit within 256 KiB. A missing, changed, malformed or unreadable document prevents the entire download. Reads on different shards do not form an atomic snapshot. Closing the picker, leaving the page or hiding the tab clears selection. Downloaded files are user-controlled copies.

Bulk deletion remains in classic. In a native one-node probe with both one and two shards, one ordinary-member batch returned HTTP 201 containing a conflict, a validation rejection and two successful revision tombstones. For one successful entry a competing leaf had appeared while the reviewed revision was still the winner. That entry reported success and the other live revision subsequently became the winner. The native bulk precondition names a parent revision and cannot require an unchanged set of live leaves at commit. A separate browser read cannot close that gap.

Run `python test/doedb-v2/page_export.py` against a disposable local test release with the normal browser suite fixture environment. The standalone additional-reader control uses one shard and one replica.

### Individual replication jobs

On the landing page, a verified named server administrator can open **Individual replication jobs** and choose **Read jobs**. This sends one native GET to `/_scheduler/jobs?limit=5&skip=N` per explicit read. No polling, replication document lookup, management request or server setting change occurs. The native handler collects and sorts records from responding nodes before slicing the list. Failed nodes can be absent. Pages are live, and their numbered positions may move between reads. The monitor exposes five records per page and the first 100 positions. An empty scheduler does not establish the outcome of earlier replications.

The native job response can contain private endpoints, job and document IDs, owners, node names, history reasons and opaque sequences. It has no field projection. The administrator's browser receives that response, bounds its decoded body to 256 KiB, and projects only the displayed fields. The UI uses position for identification. It follows the native scheduler's PID/newest-event combinations for Running, Pending and Crashed. Unrecognized combinations display Unknown. It shows native UTC start/latest-event times and reported document read, write and write-failure counters, preserving numeric tokens. Missing counters display Unreported. Invalid, ambiguous or oversized pages produce no partial results. Scope/caller checks and native GET are separate requests. Closing, canceling, hiding the page, leaving it or retiring the workspace clears displayed results. Classic provides full management.

Run `python test/doedb-v2/job_monitor.py` against the standard disposable loopback release, with an empty scheduler, fixture administrator/member sessions and a writable DOE_SCREENSHOTS. It creates and cleans up synthetic replications on that listener.

### Build a Mango filter query

Open the Mango panel in a database or partition and choose **Build filters**. Add up to eight conditions joined by AND, including multiple bounds on the same field. The page limit is 1–50. Text is literal, including empty text. Number and JSON array inputs retain their original numeric spelling. Arrays accept up to 32 scalar items. **Exists** takes a boolean and **In list** takes an array. Dot-separated names address nested fields. Escaped literal-dot paths, names starting with a dollar sign, object predicates, alternate boolean logic, sorting and projections remain available through manual JSON.

**Preview JSON** builds a local preview. Transferring it to the editor takes a separate action, explicitly labeled when it replaces an existing draft. Only the existing **Run query** or **Explain query** controls send a request. Applying clears any previous Find continuation. Closing the builder or hiding/leaving the workspace discards unapplied filters. Once inserted, JSON follows the editor's existing draft lifecycle.

The workspace places document browsing first. Under **On this page**, each button
moves focus to a section available on the current route. The same sections stack
on phones. Jumps keep the URL, disclosures, drafts and pending receipts in
place. A section groups existing tools; native access checks still apply when
a tool is used. Run `python test/doedb-v2/navigation.py` against a disposable
standalone release with the admin/member fixture and the additional-reader
test configuration. Set `DOE_SCREENSHOTS` to an empty output directory.

**Local JSON draft tools.** Check JSON validates an object in the editable
document or Mango textarea. Format and Compact preserve number tokens and the
order and occurrences of keys; equivalent string escapes can change. Successful
formatting uses the editor's normal input handling. Undo formatting restores
only the immediately preceding draft while it still matches the formatter's
output. Edits, closing the panel, visibility loss and workspace retirement
clear that recovery buffer. The tools bound input and output to 65,536 UTF-16
code units; formatting also limits the walk to 4,096 values and 48 levels.
Ordinary Save, Find and Explain keep their existing behavior and server checks.
Run `python test/doedb-v2/draft_tools.py` on the standalone disposable fixture.

### Prepare a strict Mango index choice

Choose **Choose a strict index…** in the Mango editor or open **Mango indexes**. Opening reads the database-wide native inventory. Database and partition workspaces offer named JSON indexes for their own scope. A pair shared by multiple native index types is unavailable because Mango accepts only a design/name pair. In a partition, the inventory is read-only.

Choose an index, preview the exact JSON, and explicitly replace the draft. The preview sets `use_index` and `allow_fallback: false` and removes an existing top-level bookmark after review. It preserves other options, including skip, nested fields, repeated selector members and number spellings. An empty editor starts with an empty selector and limit 20. Drafts are limited to 65,536 UTF-16 code units for this action. A partition draft needs a matching scope and a limit from 1 to 50. Ambiguous top-level keys are rejected.

Find and Explain each require a separate action. For a comparison, keep the selector and other options the same, prepare each pin independently, and include `execution_stats: true` to see actual per-page counters on Find. A pin names an index at execution time. Definitions and data can change between requests. A missing or unusable strict pin can produce a native error. Run `python test/doedb-v2/index_pin.py` with the existing disposable fixture settings.

### Inspect design documents

In the signed-in database workspace, open **Design documents** and choose **List designs**. Each live page lists up to 20 IDs and revisions, with one lookahead. The list includes designs without views and does not request bodies. **Read selected revision** reads the listed revision explicitly. **Inspect this design revision** in Named views reads the revision returned by view discovery. A newer revision may exist, and older bodies may become unavailable. Refresh the list for a new selection.

Browse reported fields and definitions locally, including map/reduce source, filters, validators, updates, shows, lists, rewrites, libraries, Mango indexes, options and custom fields. Source strings are decoded for reading. **Raw revision JSON** contains the exact returned text. The two field selectors each offer up to 64 entries. Each native response is bounded to 256 KiB. Attachment stubs and conflict metadata appear only if returned. The workbench requests no attachment bytes, executes no design function, and stores no design bodies. Native authorization applies. Designs are database-wide; partition workspaces link back to the database. Run `python test/doedb-v2/design_workbench.py` with the disposable browser fixture settings.

In **Design documents**, select the `views` field and an existing named view with a custom JavaScript reducer to open **Edit this JavaScript reducer**. The editor reads the current winner and requires the inspected revision. Review both function bodies and the exact target before confirming. The server authorizes the revision-checked PUT. The change preserves the original map, siblings, custom metadata and native attachment stubs; the browser does not request attachment bytes or run the function. The workspace supports existing anonymous `function(...)` reducer expressions up to 16,384 UTF-16 code units in unambiguous designs within 256 KiB. Other definition types remain inspectable. Server validation and later query behavior depend on the native runtime.

Confirmation reads the winner with live and deleted conflict information again. A changed winner, reported sibling or differing metadata blocks this submission. A sibling may still arrive between the read and PUT. On an uncertain result, read the current saved definition and explicitly review before starting another change. A tab receipt contains target identity and revision only. Run `python test/doedb-v2/design_reducer.py` with the same disposable native and screenshot environment as the workbench regression.

**Management → Node configuration** is available on the catalog to a named server administrator. Opening the panel or changing the selection is local. **Read setting** issues one same-origin GET to the selected fixed key under `/_node/_local/_config/`, with caller and role verification around the request. The inspector accepts JSON strings containing canonical decimal digits (up to 19) or the exact CORS flags `true` and `false`, within 256 decoded bytes. Only the native unknown-config response is shown as unset. The displayed value applies to the responding node at read time. Defaults, settings on other nodes, CORS origins and effective process state cannot be determined here.

Run `python test/doedb-v2/node_settings.py` on a disposable node with the standard cookie profiles and screenshot directory. Set startup configuration to `cluster/q=1`, `cluster/n=1`, `couchdb/max_document_size=16000000` and `chttpd/enable_cors=false`. Leave `chttpd/max_http_request_size` unset. The regression reads existing settings without changing configuration.

### Recover fields from a previous document revision

In a signed-in database document workspace, open **Revisions and conflicts** and compare the winner with an available older revision in its history. **Preview replacement fields** shows all application fields that would go into the draft. **Load into document editor** checks edit admission, the historical body, the current winner and its reported history again. It opens a new unsaved draft in the ordinary editor. Save is a separate action that uses the current revision. Current ID and attachment stubs are retained. Older attachment files, deleted bodies, conflict branches and unsupported server metadata are excluded. Partition-scoped revision comparisons remain read-only. Compaction can make old bodies unavailable. Another branch can appear between separate server requests.

Run `python test/doedb-v2/recovery.py` on the disposable native browser fixture. The two-shard database exercises ordinary writes. The separate standalone reader fixture uses one shard as required by the native grant.

### Create a batch of ordinary documents

On the database-wide document list, open **Batch document actions**. Paste an array of 1–10 objects (256 KiB of UTF-8 in total), each with one explicit, distinct ordinary `_id` of up to 512 UTF-8 bytes. Other top-level underscore fields, replication options and account document IDs are excluded. Review lists every ID and the database name. Admission checks require the native standard document hint for each ID. The native bulk endpoint authorizes and validates the actual request. The partition workspace, custom routes and unsupported capability profiles do not offer a separate submission route.

Confirmation wraps the original reviewed array in `{"docs":…}` and sends one native POST using default new edits. Existing live IDs conflict. CouchDB may reuse a tombstone and can reject individual documents independently. Review each outcome. On an ambiguous reply, the tab retains only the requested IDs under the caller and database name. **Check reviewed IDs** performs one keyed read with no document bodies. It reports the current live revision, tombstone or missing row. A request may still be in flight, other writers may act, or a database name may have been reused. Acknowledging the observations clears this receipt. All subsequent submissions require a separate review and confirmation. Run `python test/doedb-v2/bulk_create.py` with the standard disposable Chromium fixture.

### Replace a batch of existing documents

Choose **Replace existing revisions** on the database-wide document list. Paste the complete proposed application bodies with their exact current `_id` and `_rev`. The same ID, count and draft size limits apply. Review reads only the specified current winners and caps their combined wire size at 256 KiB. The panel shows each revision, current body and proposed replacement. Omitted application fields will be removed. Documents with attachments, additional live or deleted conflict leaves, or unsupported reserved metadata cannot be reviewed.

Confirmation checks the caller, roles, advertised admission, and current winners again and sends one ordinary native bulk request. Native revision checks apply per document. Another change, a new conflicting leaf, or database recreation may occur between reads and the write. These checks do not create a snapshot or atomic transaction. Both modes share the same tab receipt and reconciliation. Reconciliation reports only current observations. Run `python test/doedb-v2/bulk_update.py` for the disposable one- and two-shard replacement regression.

### Delete reviewed document revisions

In **Batch document actions**, choose **Delete existing revisions**. Supply 1–10 objects containing exactly an ordinary `_id` and its current `_rev`. Review shows every target and its current body within the same 256 KiB bounds as replacement. Attached, missing, conflicted and unsupported documents block the batch. Check the separate confirmation, then choose **Delete reviewed revisions**. Confirmation repeats caller, role, admission and winner checks before submitting a single native `_bulk_docs` request containing only those IDs, revisions and server deletion markers (`_deleted: true`).

Each successful row reports its new tombstone revision. A concurrent leaf may remain visible, and other rows may conflict or be rejected independently. This operation does not purge history. An uncertain response locks all three batch modes behind the existing caller-scoped receipt and explicit keyed reconciliation. Reconciliation shows the current state and cannot identify who changed it. Run `python test/doedb-v2/bulk_delete.py` on the disposable loopback fixture.

### Full-text search

In a signed-in database workspace, open **Design documents**, list designs, and read the revision containing the named search index. **Full-text search** lists supported string index definitions from that single bounded revision. Select an index, choose database-wide or one partition, then explicitly search with Lucene syntax. The current native index may have changed since the design revision was inspected. A design setting can require a particular scope. Unknown/inherited scope requires a choice. The partition workspace links to the database design inspector. A rejected scoped search never falls back to a global search.

The read-only POST requests at most 25 hits and excludes document bodies. Results show the native match count, IDs and stored fields within a 256 KiB response limit. Numeric spelling is preserved from the search response. Search indexes can convert field values during indexing. To inspect other matches, narrow the query. The workbench does not retain bookmarks or execute design JavaScript in the browser. Native database authorization and Clouseau availability determine which searches succeed.

Run `python test/doedb-v2/search.py` with the disposable loopback environment above, a compatible connected Clouseau peer and a writable DOE_SCREENSHOTS directory. Run the same script with DOE_SEARCH_OFF=1 on a disposable release configured with an unavailable peer to exercise the native 503 response. Synthetic writes create and clean up the fixture databases.
