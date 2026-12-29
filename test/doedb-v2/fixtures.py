"""Standalone, disposable fixture shared by native query browser tests."""
import json
from urllib.parse import quote


def grant_document_reader(fixture, base, database, member):
    local = base + "/_node/_local/"
    descriptor = fixture.get(local + "_dbs/" + database).json()
    full_range = "00000000-ffffffff"
    nodes = fixture.get(base + "/_membership").json()["cluster_nodes"]
    assert len(nodes) == 1
    assert descriptor["by_node"] == {nodes[0]: [full_range]}
    assert descriptor["by_range"] == {full_range: nodes}
    suffix = descriptor["shard_suffix"]
    if isinstance(suffix, list):
        suffix = bytes(suffix).decode("ascii")
    shard = "shards/" + full_range + "/" + database + suffix
    uuid = fixture.get(local + quote(shard, safe="")).json()["uuid"]
    grant = json.dumps({"shard_uuid": uuid, "names": [member], "roles": []})
    path = local + "_config/doedb_additional_readers/" + database
    assert fixture.put(path, data=json.dumps(grant),
                       headers={"Content-Type": "application/json", "X-Couch-Persist": "false"}).ok
    return path
