# Proposed database action grants

## Compatibility and activation

Existing databases use CouchDB's `_security` object. The server authenticates the
request into a name and roles. For a database request, chttpd opens the database
through Fabric with that context. Members can read and write ordinary documents.
Database admins can also manage the database's security and design documents.
Legacy `readers` and public databases with empty member lists retain their
existing meaning.

Introduce a separately activated, versioned policy per database. Require an
explicit server-admin migration after all nodes support enforcement. CouchDB
already accepts extra security-object properties, so the presence of a new JSON
field alone must never activate the policy. A migration should show the grants
derived from the current security object, including anonymous access, and require
an explicit choice for each action. A rollback must restore the approved legacy
security object before a node running old code can serve that database.

## Decisions and enforcement

For an activated database, give each of `read`, `write` and `admin` its own sets
of exact user names and role names. Either kind of match grants that action.
An omitted or empty set grants nothing. Reject unknown actions, malformed
grants and unsupported versions on policy updates. Fail closed when an active
policy cannot be loaded. Preserve the server-admin recovery path and existing
system-database restrictions. Keep policy updates auditable and restricted to
authorized administrators. Document that an administrator who can edit grants
can grant themselves additional actions.

| Action | Operations to cover |
| --- | --- |
| Read | Documents, attachments, database metadata, all-docs, views, Mango queries, changes, bulk-get, revision lookups and partition equivalents |
| Write | Ordinary document and attachment mutations, deletions, COPY destination and both bulk-docs edit modes |
| Admin | Security changes, design documents, index definitions and database maintenance currently available to database admins |

Authorize by operation, including read-oriented POSTs. COPY needs source read
and destination write. Validate every document class within mixed batches.
Carry the original principal through Fabric and shard operations, including
retries. Keep database creation, deletion, purge and server administration under
their existing server-level requirements.

Replication must authorize each endpoint using that endpoint's credentials.
Check source reads, target writes, revision comparisons and checkpoint reads and
writes separately. A write-only target must not acquire general read access
through replication. Until a narrower revision/checkpoint capability is designed
and tested, require the corresponding read or write action on each endpoint,
even when that prevents a read-only source from persisting a checkpoint. Test
one-shot, continuous and scheduler-driven jobs, revocation during a running job
and the single-document fallback when bulk reads are unavailable.

## Delivery and acceptance

1. Keep Fauxton's global catalog admin-only by default. Handle a denied catalog
   request with a known-database entry field that opens the existing database
   route. A future discovery API must authorize each result before pagination,
   counts and serialization. Surface access through the requesting user's
   context and define behavior when one database's security cannot be read.
2. Implement the decision function and table-driven tests before activating
   enforcement. Cover exact names, multiple roles, anonymous users, empty and
   malformed policies, all combinations of the three actions and legacy
   behavior with the feature inactive.
3. Exercise public HTTP routes and underlying shard operations on a disposable
   cluster. Cover read-only, write-only, admin-only and combined grants, server
   admins, attachments, mixed bulk requests, both replication directions,
   checkpoint permissions and policy revocation. Verify normal status codes and
   resulting database state. Verify compatibility during mixed-version upgrades
   and recovery before enabling migration.
