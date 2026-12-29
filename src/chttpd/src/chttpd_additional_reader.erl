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

-module(chttpd_additional_reader).
-export([authorize/2, with_granted_shard/4, eligible_database/1]).

-include_lib("couch/include/couch_db.hrl").

%% Legacy membership was denied. Only the selected operation gets access
%% to the checked handle. Never turn a read grant into a database member.
authorize(
    #httpd{
        path_parts = [Name | Path],
        method = Method,
        user_ctx = #user_ctx{name = User, roles = Roles}
    } = Req,
    {forbidden, <<"You are not allowed to access this db.">>} = Denial
) when
    is_binary(User), is_list(Roles)
->
    case supported_read(Method, Path) of
        false ->
            throw(Denial);
        true ->
            Uuid = policy_uuid(Name, User, Roles, Denial),
            Serve = fun() ->
                [Route | _] = Path,
                case chttpd_handlers:db_handler(Route, default) of
                    default ->
                        Run = fun(Db) -> chttpd_db:db_req(Req, Db) end,
                        with_shard(Name, Req#httpd.user_ctx, Uuid, Denial, Run);
                    _ ->
                        throw(Denial)
                end
            end,
            {additional_reader, Req, Serve, Denial}
    end;
authorize(_, Denial) ->
    throw(Denial).

supported_read(Method, [<<"_all_docs">>]) when Method =:= 'GET'; Method =:= 'POST' ->
    true;
supported_read('GET', [<<First, _/binary>> | _]) when First =/= $_ ->
    true;
supported_read(_, _) ->
    false.

with_granted_shard(Name, #user_ctx{name = User, roles = Roles} = Ctx, Denial, Fun) when
    is_binary(User), is_list(Roles)
->
    Uuid = policy_uuid(Name, User, Roles, Denial),
    with_shard(Name, Ctx, Uuid, Denial, Fun).

policy_uuid(Name, User, Roles, Denial) ->
    case config:get("doedb_additional_readers", binary_to_list(Name)) of
        undefined -> throw(Denial);
        Json -> granted_uuid(Json, User, Roles, Denial)
    end.

granted_uuid(Json, User, Roles, Denial) ->
    %% Retain duplicate keys during decoding. Ambiguous and unsupported
    %% policies give no additional access.
    case catch jiffy:decode(Json) of
        {Props} when is_list(Props) ->
            case lists:sort(Props) of
                [{<<"names">>, Names}, {<<"roles">>, Grants}, {<<"shard_uuid">>, Uuid}] when
                    is_list(Names), is_list(Grants), is_binary(Uuid), byte_size(Uuid) =:= 32
                ->
                    case
                        lists:all(fun is_binary/1, Names ++ Grants) andalso
                            (lists:member(User, Names) orelse
                                not ordsets:is_disjoint(
                                    ordsets:from_list(Grants), ordsets:from_list(Roles)
                                ))
                    of
                        true -> Uuid;
                        false -> throw(Denial)
                    end;
                _ ->
                    throw(Denial)
            end;
        _ ->
            throw(Denial)
    end.

with_shard(Name, Ctx, Uuid, Denial, Fun) ->
    case eligible_database(Name) andalso mem3:nodes() =:= [node()] of
        true -> ok;
        false -> throw(Denial)
    end,
    %% Use the persisted descriptor, not a routing-cache entry. Refuse
    %% resharded or replicated layouts rather than return partial results.
    case mem3_util:open_db_doc(Name) of
        {ok, #doc{body = {Props}}} ->
            Local = atom_to_binary(node()),
            Range = <<"00000000-ffffffff">>,
            case
                {
                    proplists:get_value(<<"by_node">>, Props),
                    proplists:get_value(<<"by_range">>, Props)
                }
            of
                {{[{Local, [Range]}]}, {[{Range, [Local]}]}} ->
                    [Shard] = mem3_util:build_ordered_shards(Name, Props),
                    serve_shard(mem3:name(Shard), Ctx, Uuid, Denial, Fun);
                _ ->
                    throw(Denial)
            end;
        _ ->
            throw(Denial)
    end.

serve_shard(Shard, Ctx, Uuid, Denial, Fun) ->
    case couch_db:open_int(Shard, [{user_ctx, Ctx}]) of
        {ok, Db} ->
            try
                case couch_db:get_uuid(Db) =:= Uuid andalso not couch_db:is_system_db(Db) of
                    true -> Fun(Db);
                    false -> throw(Denial)
                end
            after
                couch_db:close(Db)
            end;
        _ ->
            throw(Denial)
    end.

eligible_database(Name) ->
    Name =:= couch_db:normalize_dbname(Name) andalso
        not couch_db:is_system_db_name(Name) andalso
        couch_db:dbname_suffix(Name) =/=
            iolist_to_binary(config:get("couchdb", "users_db_suffix", "_users")) andalso
        not lists:member(Name, [
            mem3_sync:nodes_db(),
            mem3_sync:shards_db(),
            list_to_binary(config:get("chttpd_auth", "authentication_db", "_users")),
            list_to_binary(config:get("couch_httpd_auth", "authentication_db", "_users"))
        ]).
