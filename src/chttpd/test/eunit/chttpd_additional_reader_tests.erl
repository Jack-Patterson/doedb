% Licensed under the Apache License, Version 2.0 (the "License"); you may not
% use this file except in compliance with the License. You may obtain a copy of
% the License at
%
%   http://www.apache.org/licenses/LICENSE-2.0
%
% Unless required by applicable law or agreed to in writing, software
% distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
% WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
% License for the specific language governing permissions and limitations under
% the License.

-module(chttpd_additional_reader_tests).

-include_lib("couch/include/couch_eunit.hrl").
-include_lib("couch/include/couch_db.hrl").

additional_reader_test_() ->
    {setup, fun() -> test_util:start_couch([chttpd, mango, couch_replicator]) end,
        fun test_util:stop_couch/1, {timeout, 90, fun lifecycle/0}}.

lifecycle() ->
    [Name, Users, Source] = [?tempdb() || _ <- lists:seq(1, 3)],
    Admin = "readerfixtureadmin",
    Reader = "readerfixtureuser",
    Writer = "readerfixturewriter",
    Pass = "fixture-only",
    Base = "http://127.0.0.1:" ++ integer_to_list(mochiweb_socket_server:get(chttpd, port)),
    Url = Base ++ "/" ++ binary_to_list(Name),
    Cap = Base ++ "/_doedb_capabilities/" ++ binary_to_list(Name),
    CapDoc = Cap ++ "?doc_id=seed",
    Read = [<<"list_documents">>, <<"read_document">>, <<"read_attachment">>],
    Write = Read ++ [<<"submit_document">>],
    Hidden = #{<<"error">> => <<"not_found">>},
    UsersUrl = Base ++ "/" ++ binary_to_list(Users),
    SourceUrl = Base ++ "/" ++ binary_to_list(Source),
    OldAuthDb = config:get("chttpd_auth", "authentication_db"),
    A = auth(Admin, Pass),
    R = auth(Reader, Pass),
    W = auth(Writer, Pass),
    ok = config:set(
        "admins", Admin, binary_to_list(couch_passwords:hash_admin_password(Pass)), false
    ),
    try
        [req(201, put, U ++ "?q=1&n=1", A, #{}) || U <- [UsersUrl, Url, SourceUrl]],
        req(200, put, UsersUrl ++ "/_security", A, #{
            members => #{names => [list_to_binary(Writer)]}
        }),
        config:set("chttpd_auth", "authentication_db", binary_to_list(Users), false),
        [
            req(
                201,
                put,
                UsersUrl ++ "/org.couchdb.user:" ++ N,
                A,
                #{
                    type => <<"user">>,
                    name => list_to_binary(N),
                    roles => Roles,
                    password => list_to_binary(Pass)
                }
            )
         || {N, Roles} <- [{Reader, [<<"analyst">>]}, {Writer, []}]
        ],
        req(200, put, Url ++ "/_security", A, #{members => #{}}),
        req(201, put, Url ++ "/public", R, #{v => 1}),
        ?assertEqual(Hidden, req(404, get, CapDoc, [], undefined)),
        capabilities(Write, <<"admitted">>, CapDoc, R),
        req(200, get, Url ++ "/public", [], undefined),
        req(200, put, Url ++ "/_security", A, #{members => #{names => [list_to_binary(Writer)]}}),
        #{<<"rev">> := Rev} = req(201, put, Url ++ "/seed", W, #{
            v => 1,
            '_attachments' => #{
                <<"note.txt">> => #{
                    content_type => <<"application/octet-stream">>, data => <<"aGk=">>
                }
            }
        }),
        req(201, put, SourceUrl ++ "/incoming", A, #{v => 3}),
        req(201, put, Url ++ "/_local/private", A, #{v => 4}),
        req(201, put, Url ++ "/_design/example", A, #{
            views => #{
                docs =>
                    #{map => <<"function(doc){emit(doc._id,1);}">>}
            }
        }),
        [S] = mem3:local_shards(Name),
        Shard = mem3:name(S),
        Uuid = couch_util:with_db(Shard, fun couch_db:get_uuid/1),
        Key = binary_to_list(Name),
        Policy = #{shard_uuid => Uuid, names => [], roles => [<<"analyst">>]},
        req(403, get, Url ++ "/seed", R, undefined),
        ?assertEqual(Hidden, req(404, get, CapDoc, R, undefined)),
        ?assertEqual(Hidden, req(404, get, Cap ++ "-missing", R, undefined)),
        put_policy(Key, Policy),
        capabilities(Read, <<"not_admitted">>, CapDoc, R),
        capabilities(Read, <<"not_admitted">>, Cap ++ "?doc_id=absent", R),
        capabilities([<<"list_documents">>], Cap, R),
        capabilities([<<"list_documents">>], Cap ++ "?doc_id=", W),
        capabilities(Write, <<"admitted">>, CapDoc, W),
        capabilities(Write, <<"admitted">>, CapDoc, A),
        hidden_capability(CapDoc, [{"Prefer", "return=minimal"} | R]),
        hidden_capability(CapDoc, [{"Prefer", "RETURN=MINIMAL"} | W]),
        capabilities(Read, <<"not_admitted">>, CapDoc, [{"Prefer", "return=minimal, wait=5"} | R]),
        capabilities([<<"list_documents">>], Cap ++ "?doc_id=_security", R),
        ?assertEqual(Hidden, req(404, post, Cap, R, #{})),
        read_variants(Url, R, W),
        all_docs_pages(Url, R, W),
        custom_users_suffix(Base, A, R, Writer, Policy),
        guarded_routes(Name, Url, R, W),
        hidden_capability(Base ++ "/_doedb_capabilities/_all_dbs", W),
        hidden_capability(Base ++ "/_doedb_capabilities/Example", W),
        capability_extensions(CapDoc, R, W),
        excluded_databases(Base, Users, A, R, Writer, Policy),
        Seed = req(200, get, Url ++ "/seed", R, undefined),
        ?assertMatch(#{<<"_rev">> := Rev, <<"v">> := 1}, Seed),
        {ok, 200, _, <<"hi">>} = test_request:get(Url ++ "/seed/note.txt", R),
        #{<<"rows">> := [#{<<"doc">> := Seed}]} = req(
            200, post, Url ++ "/_all_docs?include_docs=true", R, #{keys => [<<"seed">>]}
        ),
        req(200, get, Url ++ "/_all_docs", R, undefined),
        #{<<"rows">> := [#{<<"error">> := <<"not_found">>}]} = req(
            200, post, Url ++ "/_all_docs?include_docs=true", R, #{keys => [<<"_local/private">>]}
        ),
        req(403, get, Url, R, undefined),
        req(401, get, Url ++ "/seed", [], undefined),
        Before = couch_util:with_db(Shard, fun couch_db:get_update_seq/1),
        req(403, post, Url, R, #{v => 8}),
        req(403, delete, Url ++ "/seed/note.txt?rev=" ++ binary_to_list(Rev), R, undefined),
        req(403, put, Url ++ "/seed", R, #{'_rev' => Rev, v => 2}),
        Bulk = #{docs => [#{'_id' => <<"seed">>, '_rev' => Rev, v => 2}, #{'_id' => <<"bulk">>}]},
        req(403, post, Url ++ "/_bulk_docs", R, Bulk),
        req(403, post, Url ++ "/_bulk_docs", R, #{
            new_edits => false,
            docs => [#{'_id' => <<"imported">>, '_rev' => <<"1-00000000000000000000000000000001">>}]
        }),
        {ok, 403, _, _} = test_request:put(
            Url ++ "/seed/new.txt?rev=" ++ binary_to_list(Rev), R, "example"
        ),
        {ok, 403, _, _} = test_request:copy(Url ++ "/seed", [{"Destination", "copy"} | R]),
        req(403, delete, Url ++ "/seed?rev=" ++ binary_to_list(Rev), R, undefined),
        req(403, put, Url ++ "/_local/checkpoint", R, #{sequence => 1}),
        req(403, get, Url ++ "/_local/checkpoint", R, undefined),
        req(403, put, Url ++ "/_design/extra", R, #{views => #{}}),
        req(403, put, Url ++ "/_security", R, #{members => #{}}),
        req(403, post, Url ++ "/_compact", R, #{}),
        req(401, post, Url ++ "/_purge", R, #{seed => [Rev]}),
        req(403, post, Url ++ "/_find", R, #{selector => #{v => 1}}),
        req(403, get, Url ++ "/_changes", R, undefined),
        req(403, get, Url ++ "/_design/example/_view/docs", R, undefined),
        req(200, post, Url ++ "/_find", W, #{selector => #{v => 1}}),
        req(200, get, Url ++ "/_changes", W, undefined),
        req(200, get, Url ++ "/_design/example/_view/docs", W, undefined),
        SourceLocal = local_docs(SourceUrl, A),
        DestLocal = local_docs(Url, A),
        From = endpoint(SourceUrl, Admin, Pass),
        Restricted = endpoint(Url, Reader, Pass),
        Forbidden = #{<<"error">> => <<"forbidden">>, <<"reason">> => list_to_binary(Url ++ "/")},
        ?assertEqual(Forbidden, replicate(403, Base, A, From, Restricted)),
        ?assertEqual(Forbidden, replicate(403, Base, A, Restricted, From)),
        ?assertEqual(SourceLocal, local_docs(SourceUrl, A)),
        ?assertEqual(DestLocal, local_docs(Url, A)),
        ?assertEqual(Before, couch_util:with_db(Shard, fun couch_db:get_update_seq/1)),
        ?assertEqual(Seed, req(200, get, Url ++ "/seed", A, undefined)),
        [
            req(404, get, Url ++ "/" ++ Id, A, undefined)
         || Id <- ["bulk", "imported", "copy", "incoming", "_local/checkpoint"]
        ],
        #{<<"history">> := [#{<<"docs_written">> := 1} | _]} =
            replicate(200, Base, A, From, endpoint(Url, Writer, Pass)),
        #{<<"v">> := 3} = req(200, get, Url ++ "/incoming", A, undefined),
        [#{<<"id">> := Checkpoint}] = local_docs(SourceUrl, A) -- SourceLocal,
        [#{<<"id">> := Checkpoint}] = local_docs(Url, A) -- DestLocal,
        put_policy(Key, Policy#{names => [list_to_binary(N) || N <- [Reader, Writer]], roles => []}),
        capabilities(Write, <<"admitted">>, CapDoc, W),
        [#{<<"ok">> := true}, #{<<"ok">> := true}] = req(201, post, Url ++ "/_bulk_docs", W, Bulk),
        #{<<"v">> := 2} = req(200, get, Url ++ "/seed", A, undefined),
        req(200, get, Url ++ "/seed", R, undefined),
        put_policy(Key, Policy#{shard_uuid => couch_uuids:random()}),
        req(403, get, Url ++ "/seed", R, undefined),
        {Fields} = jiffy:decode(jiffy:encode(Policy)),
        [
            begin
                put_policy(Key, Invalid),
                req(403, get, Url ++ "/seed", R, undefined)
            end
         || Invalid <- [
                {[{<<"names">>, []} | Fields]},
                Policy#{extra => true},
                maps:remove(shard_uuid, Policy),
                Policy#{names => [42]}
            ]
        ],
        put_policy(Key, Policy#{roles => <<"analyst">>}),
        req(403, get, Url ++ "/seed", R, undefined),
        put_policy(Key, Policy),
        req(200, get, Url ++ "/seed", R, undefined),
        config:delete("doedb_additional_readers", Key, false),
        req(403, get, Url ++ "/seed", R, undefined),
        ?assertEqual(Hidden, req(404, get, CapDoc, R, undefined)),
        req(201, put, Url ++ "/off", W, #{v => 2}),
        req(201, post, Url ++ "/_bulk_docs", W, #{docs => [#{'_id' => <<"offbulk">>}]}),
        req(201, put, Url ++ "/_local/checkpoint", W, #{sequence => 1}),
        req(201, put, Url ++ "/_design/extra", A, #{views => #{}}),
        put_policy(Key, Policy),
        req(200, delete, Url, A, undefined),
        req(201, put, Url ++ "?q=1&n=1", A, #{}),
        Private = #{members => #{names => [list_to_binary(Writer)]}},
        req(200, put, Url ++ "/_security", A, Private),
        req(201, put, Url ++ "/seed", W, #{v => 99}),
        ?assertEqual(Hidden, req(404, get, CapDoc, R, undefined)),
        req(403, get, Url ++ "/seed", R, undefined),
        req(200, delete, Url, A, undefined),
        req(201, put, Url ++ "?q=2&n=1", A, #{}),
        req(200, put, Url ++ "/_security", A, Private),
        [OneShard, _] = mem3:local_shards(Name),
        OneUuid = couch_util:with_db(mem3:name(OneShard), fun couch_db:get_uuid/1),
        put_policy(Key, Policy#{shard_uuid => OneUuid}),
        req(403, get, Url ++ "/_all_docs", R, undefined)
    after
        config:delete("doedb_additional_readers", binary_to_list(Name), false),
        [fabric:delete_db(N, [?ADMIN_CTX]) || N <- [Name, Source, Users]],
        case OldAuthDb of
            undefined -> config:delete("chttpd_auth", "authentication_db", false);
            _ -> config:set("chttpd_auth", "authentication_db", OldAuthDb, false)
        end,
        config:delete("admins", Admin, false)
    end.

read_variants(Url, R, W) ->
    Hist = Url ++ "/history",
    #{<<"rev">> := Old} = req(201, put, Hist, W, #{v => 1}),
    #{<<"rev">> := Current} = req(201, put, Hist, W, #{'_rev' => Old, v => 2}),
    RevUrl = Hist ++ "?rev=" ++ binary_to_list(Old),
    #{<<"v">> := 1} = req(200, get, RevUrl, R, undefined),
    #{<<"_rev">> := Current, <<"v">> := 2} = req(200, get, RevUrl ++ "&latest=true", R, undefined),
    Keys = cow_qs:urlencode(jiffy:encode([Current, Old, Old])),
    lists:foreach(
        fun({Status, Path}) ->
            ?assertEqual(req(Status, get, Path, W, undefined), req(Status, get, Path, R, undefined))
        end,
        [
            {200, Hist ++ "?open_revs=all"},
            {200, Hist ++ "?open_revs=" ++ binary_to_list(Keys)},
            {404, Url ++ "/missing?open_revs=all"},
            {200, Hist ++ "?revs=true&r=1"},
            {200, Url ++ "/seed?attachments=true"},
            {200, Url ++ "/_all_docs?key=%22seed%22&include_docs=true"}
        ]
    ),
    req(400, get, Hist ++ "?r=2", R, undefined),
    req(400, get, Url ++ "/_all_docs?update_seq=true", R, undefined),
    req(403, post, Url ++ "/_explain", R, #{selector => #{v => 1}}),
    Headers = [{"X-Couch-Request-ID", "reader-test"} | R],
    lists:foreach(
        fun(Path) ->
            {ok, 200, H, <<>>} = test_request:request(head, Url ++ Path, Headers),
            ?assertEqual(<<"reader-test">>, proplists:get_value(<<"x-couch-request-id">>, H)),
            ?assert(is_binary(proplists:get_value(<<"x-couchdb-body-time">>, H)))
        end,
        ["/seed", "/seed/note.txt", "/_all_docs"]
    ),
    {ok, 200, H, _} = test_request:get(Hist, Headers),
    Etag = proplists:get_value(<<"etag">>, H),
    {ok, 304, _, <<>>} = test_request:get(Hist, [{"If-None-Match", Etag} | Headers]),
    {ok, 206, _, <<"h">>} = test_request:get(Url ++ "/seed/note.txt", [{"Range", "bytes=0-0"} | R]),
    meck:new(chttpd_stats, [passthrough]),
    try
        req(200, get, Hist, R, undefined),
        req(200, get, Hist ++ "?open_revs=all", R, undefined),
        ?assertEqual(1, meck:num_calls(chttpd_stats, incr_reads, [])),
        ?assertEqual(1, meck:num_calls(chttpd_stats, incr_reads, [1]))
    after
        meck:unload(chttpd_stats)
    end.

all_docs_pages(Url, R, W) ->
    DocUrl = Url ++ "/page-b",
    #{<<"rev">> := Rev} = req(201, put, DocUrl, W, #{v => 2}),
    req(200, delete, DocUrl ++ "?rev=" ++ binary_to_list(Rev), W, undefined),
    [req(201, put, Url ++ "/" ++ Id, W, #{v => 3}) || Id <- ["page-a", "page-c", "page-d"]],
    All = Url ++ "/_all_docs",
    Keys = [<<"page-c">>, <<"page-b">>, <<"page-missing">>, <<"page-a">>, <<"page-c">>],
    lists:foreach(
        fun({Ks, Query}) ->
            Expected = req(200, post, All ++ Query, W, #{keys => Ks}),
            #{<<"offset">> := null} = Expected,
            ?assertEqual({Query, Expected}, {Query, req(200, post, All ++ Query, R, #{keys => Ks})})
        end,
        [
            {[], ""},
            {Keys, ""},
            {Keys, "?include_docs=true"},
            {Keys, "?skip=1&limit=2&include_docs=true"},
            {Keys, "?descending=true&skip=1&limit=3"},
            {Keys, "?skip=99"},
            {Keys, "?limit=0"}
        ]
    ),
    bounded_key_lookups(All, R),
    Enc = binary_to_list(cow_qs:urlencode(jiffy:encode(Keys))),
    ?assertEqual(
        req(200, get, All ++ "?keys=" ++ Enc, W, undefined),
        req(200, get, All ++ "?keys=" ++ Enc, R, undefined)
    ),
    lists:foreach(
        fun(Query) ->
            Expected = req(200, get, All ++ Query, W, undefined),
            ?assertEqual({Query, Expected}, {Query, req(200, get, All ++ Query, R, undefined)})
        end,
        [
            "?startkey=%22page-a%22&endkey=%22page-d%22",
            "?startkey=%22page-a%22&endkey=%22page-d%22&skip=1&limit=1",
            "?startkey=%22page-d%22&endkey=%22page-a%22&descending=true&limit=2",
            "?startkey=%22page-a%22&endkey=%22page-a%22&skip=2",
            "?startkey=%22zzz%22&limit=0"
        ]
    ).

bounded_key_lookups(All, R) ->
    Keys = [<<"page-a">>, <<"page-b">>, <<"page-c">>, <<"page-d">>],
    Enc = binary_to_list(cow_qs:urlencode(jiffy:encode(Keys))),
    Section = "query_server_config",
    Previous = config:get(Section, "query_limit"),
    meck:new(couch_db, [passthrough]),
    try
        config:set(Section, "query_limit", "2", false),
        lists:foreach(
            fun({Query, Counts}) ->
                meck:reset(couch_db),
                req(200, post, All ++ Query, R, #{keys => Keys}),
                Actual = [meck:num_calls(couch_db, get_doc_info, ['_', K]) || K <- Keys],
                ?assertEqual({Query, Counts}, {Query, Actual})
            end,
            [
                {"?skip=1&limit=2", [0, 1, 1, 0]},
                {"?descending=true&limit=1", [0, 0, 0, 1]},
                {"?limit=0", [0, 0, 0, 0]},
                {"?skip=5", [0, 0, 0, 0]}
            ]
        ),
        meck:reset(couch_db),
        #{<<"rows">> := Rows} = req(200, get, All ++ "?skip=1&keys=" ++ Enc, R, undefined),
        ?assertEqual([<<"page-b">>, <<"page-c">>], [maps:get(<<"key">>, Row) || Row <- Rows]),
        ?assertEqual([0, 1, 1, 0], [meck:num_calls(couch_db, get_doc_info, ['_', K]) || K <- Keys]),
        req(400, get, All ++ "?keys=%5B%5D&limit=3", R, undefined)
    after
        case Previous of
            undefined -> config:delete(Section, "query_limit", false);
            _ -> config:set(Section, "query_limit", Previous, false)
        end,
        meck:unload(couch_db)
    end.

custom_users_suffix(Base, A, R, Writer, Policy) ->
    UsersSuffix = "reader-fixture-users",
    Name = <<(?tempdb())/binary, "/", (list_to_binary(UsersSuffix))/binary>>,
    Key = binary_to_list(Name),
    Url = Base ++ "/" ++ binary_to_list(cow_qs:urlencode(Name)),
    Original = config:get("couchdb", "users_db_suffix"),
    req(201, put, Url ++ "?q=1&n=1", A, #{}),
    try
        req(200, put, Url ++ "/_security", A, #{members => #{names => [list_to_binary(Writer)]}}),
        req(201, put, Url ++ "/sample", A, #{v => 1}),
        [S] = mem3:local_shards(Name),
        Uuid = couch_util:with_db(mem3:name(S), fun couch_db:get_uuid/1),
        Grant = Policy#{shard_uuid => Uuid},
        put_policy(Key, Grant),
        req(200, get, Url ++ "/sample", R, undefined),
        config:delete("doedb_additional_readers", Key, false),
        config:set("couchdb", "users_db_suffix", UsersSuffix, false),
        put_policy(Key, Grant),
        hidden_capability(
            Base ++ "/_doedb_capabilities/" ++ binary_to_list(cow_qs:urlencode(Name)), A
        ),
        req(403, get, Url ++ "/sample", R, undefined)
    after
        config:delete("doedb_additional_readers", Key, false),
        case Original of
            undefined -> config:delete("couchdb", "users_db_suffix", false);
            _ -> config:set("couchdb", "users_db_suffix", Original, false)
        end,
        fabric:delete_db(Name, [?ADMIN_CTX])
    end.

guarded_routes(Name, Url, R, W) ->
    [Origin, _] = string:split(Url, "/", trailing),
    CapUrl = Origin ++ "/_doedb_capabilities/" ++ binary_to_list(Name),
    meck:new(chttpd_handlers, [passthrough]),
    try
        meck:expect(chttpd_handlers, db_handler, fun
            (<<"custom">>, _) -> fun(Req, _) -> chttpd:send_json(Req, 200, true) end;
            (Key, Default) -> meck:passthrough([Key, Default])
        end),
        capabilities([<<"list_documents">>], CapUrl ++ "?doc_id=custom", R),
        capabilities([<<"list_documents">>], CapUrl ++ "?doc_id=custom", W),
        true = req(200, get, Url ++ "/custom", W, undefined),
        req(403, get, Url ++ "/custom", R, undefined),
        meck:expect(chttpd_handlers, db_handler, fun
            (Key, _) when Key =:= <<"custom">>; Key =:= <<"_all_docs">> ->
                fun(Req, _) -> chttpd:send_json(Req, 200, true) end;
            (Key, Default) ->
                meck:passthrough([Key, Default])
        end),
        hidden_capability(CapUrl ++ "?doc_id=custom", R),
        capabilities(
            [<<"read_document">>, <<"read_attachment">>],
            <<"not_admitted">>,
            CapUrl ++ "?doc_id=seed",
            R
        ),
        meck:expect(chttpd_handlers, url_handler, fun
            (Key, Default) when Key =/= Name ->
                meck:passthrough([Key, Default]);
            (_, _) ->
                fun(Req) -> chttpd:send_json(Req, 200, true) end
        end),
        hidden_capability(CapUrl, W),
        true = req(200, get, Url ++ "/seed", W, undefined),
        req(403, get, Url ++ "/seed", R, undefined)
    after
        meck:unload(chttpd_handlers)
    end,
    meck:new(mem3, [passthrough]),
    try
        meck:expect(mem3, nodes, fun() -> [node(), 'other@invalid'] end),
        hidden_capability(CapUrl, R),
        req(403, get, Url ++ "/seed", R, undefined)
    after
        meck:unload(mem3)
    end.

excluded_databases(Base, Users, A, R, Writer, Policy) ->
    Sys = <<(?tempdb())/binary, "/_users">>,
    SystemUrl = Base ++ "/" ++ binary_to_list(cow_qs:urlencode(Sys)),
    req(201, put, SystemUrl ++ "?q=1&n=1", A, #{}),
    try
        req(200, put, SystemUrl ++ "/_security", A, #{
            members => #{names => [list_to_binary(Writer)]}
        }),
        req(
            201,
            put,
            SystemUrl ++ "/org.couchdb.user:" ++ Writer,
            A,
            #{type => <<"user">>, name => list_to_binary(Writer), roles => []}
        ),
        lists:foreach(
            fun({Db, Url}) ->
                [S] = mem3:local_shards(Db),
                Uuid = couch_util:with_db(mem3:name(S), fun couch_db:get_uuid/1),
                put_policy(binary_to_list(Db), Policy#{shard_uuid => Uuid}),
                try
                    hidden_capability(
                        Base ++ "/_doedb_capabilities/" ++ binary_to_list(cow_qs:urlencode(Db)), A
                    ),
                    req(403, get, Url ++ "/org.couchdb.user:" ++ Writer, R, undefined)
                after
                    config:delete("doedb_additional_readers", binary_to_list(Db), false)
                end
            end,
            [{Users, Base ++ "/" ++ binary_to_list(Users)}, {Sys, SystemUrl}]
        )
    after
        fabric:delete_db(Sys, [?ADMIN_CTX])
    end.

hidden_capability(Url, Headers) ->
    ?assertEqual(#{<<"error">> => <<"not_found">>}, req(404, get, Url, Headers, undefined)).

capability_extensions(Url, R, W) ->
    lists:foreach(
        fun({Key, Value, Headers}) ->
            Previous = config:get("chttpd", Key),
            try
                config:set("chttpd", Key, Value, false),
                hidden_capability(Url, Headers)
            after
                case Previous of
                    undefined -> config:delete("chttpd", Key, false);
                    _ -> config:set("chttpd", Key, Previous, false)
                end
            end
        end,
        [
            {"prefer_minimal", "Cache-Control, Content-Type", [{"Prefer", "return=minimal"} | R]},
            {"prefer_minimal", "Content-Type", [{"Prefer", "return=minimal"} | R]},
            {"authentication_handlers", "{couch_httpd_auth, cookie_authentication_handler}", R}
        ]
    ),
    %% Simulate EPI registrations without executing any custom handler.
    meck:new(couch_epi, [passthrough]),
    try
        lists:foreach(
            fun({Service, Hook, Arity}) ->
                Handle = couch_epi:get_handle(Service),
                meck:expect(couch_epi, is_configured, fun(H, F, A) ->
                    {H, F, A} =:= {Handle, Hook, Arity} orelse meck:passthrough([H, F, A])
                end),
                hidden_capability(Url, R),
                hidden_capability(Url, W)
            end,
            [
                {chttpd_auth, authenticate, 1},
                {chttpd_auth, authorize, 1},
                {chttpd, before_request, 1},
                {chttpd, before_response, 4},
                {couch_db, validate_dbname, 2},
                {couch_db, check_is_admin, 1}
            ]
        )
    after
        meck:unload(couch_epi)
    end.

capabilities(Ops, Url, Auth) ->
    assert_report(#{<<"version">> => 1, <<"operations">> => Ops}, Url, Auth).

capabilities(Ops, Submission, Url, Auth) ->
    assert_report(
        #{<<"version">> => 1, <<"operations">> => Ops, <<"document_submission">> => Submission},
        Url,
        Auth
    ).

assert_report(Expected, Url, Auth) ->
    {ok, 200, Headers, Body} = test_request:get(Url, Auth),
    ?assertEqual(<<"private, no-store">>, proplists:get_value(<<"cache-control">>, Headers)),
    ?assertEqual(Expected, jiffy:decode(Body, [return_maps])).

auth(User, Pass) ->
    [
        {basic_auth, {User, Pass}},
        {"Accept", "application/json"},
        {"Content-Type", "application/json"}
    ].

put_policy(Key, Policy) ->
    config:set("doedb_additional_readers", Key, binary_to_list(jiffy:encode(Policy)), false).

endpoint(Url, User, Pass) ->
    #{
        url => list_to_binary(Url),
        auth => #{basic => #{username => list_to_binary(User), password => list_to_binary(Pass)}}
    }.

replicate(Status, Base, A, From, To) ->
    req(Status, post, Base ++ "/_replicate", A, #{source => From, target => To}).

local_docs(Url, Auth) ->
    #{<<"rows">> := Rows} = req(
        200, get, Url ++ "/_local_docs?include_system=true", Auth, undefined
    ),
    Rows.

req(Status, Method, Url, Auth, Payload) ->
    Args =
        case Payload of
            undefined -> [Url, Auth];
            _ -> [Url, Auth, jiffy:encode(Payload)]
        end,
    {ok, Got, _, Body} = apply(test_request, Method, Args),
    ?assertEqual({Status, Url}, {Got, Url}),
    jiffy:decode(Body, [return_maps]).
