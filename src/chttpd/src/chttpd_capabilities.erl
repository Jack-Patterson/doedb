% Licensed under the Apache License, Version 2.0 (the "License"); you may not
% use this file except in compliance with the License.  You may obtain a copy of
% the License at
%
%   http://www.apache.org/licenses/LICENSE-2.0
%
% Unless required by applicable law or agreed to in writing, software
% distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
% WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  See the
% License for the specific language governing permissions and limitations under
% the License.

-module(chttpd_capabilities).
-export([handle_req/1]).
-include_lib("couch/include/couch_db.hrl").

handle_req(
    #httpd{
        method = 'GET',
        path_parts = [<<"_doedb_capabilities">>, Name],
        user_ctx = #user_ctx{name = User, roles = Roles} = Ctx
    } = Req
) when
    is_binary(User), is_list(Roles)
->
    Doc = chttpd:qs_value(Req, "doc_id", undefined),
    try
        case
            not chttpd_prefer_header:prefers_minimal(Req) andalso supported_chain(Req) andalso
                supported(Name)
        of
            true -> ok;
            false -> throw(unavailable)
        end,
        case admitted_ops(Name, Ctx, Doc) of
            [] -> unavailable(Req);
            Ops -> reply(Req, 200, {[{version, 1}, {operations, Ops}]})
        end
    catch
        throw:unavailable -> unavailable(Req);
        throw:{forbidden, _} -> unavailable(Req);
        throw:{unauthorized, _} -> unavailable(Req);
        error:database_does_not_exist -> unavailable(Req);
        error:{internal_server_error, _} -> unavailable(Req)
    end;
handle_req(Req) ->
    unavailable(Req).

supported_chain(#httpd{authentication_handlers = Chain}) ->
    Configured = config:get("chttpd", "authentication_handlers"),
    application:get_env(chttpd, capability_auth_handlers) =:= {ok, {Configured, Chain}}.

supported(<<First, _/binary>> = Name) when First >= $a, First =< $z ->
    Auth = couch_epi:get_handle(chttpd_auth),
    Http = couch_epi:get_handle(chttpd),
    Db = couch_epi:get_handle(couch_db),
    not couch_epi:is_configured(Db, validate_dbname, 2) andalso
        not couch_epi:is_configured(Db, check_is_admin, 1) andalso
        couch_db:validate_dbname(Name) =:= ok andalso
        chttpd_additional_reader:eligible_database(Name) andalso
        chttpd_handlers:url_handler(list_to_binary(chttpd:quote(Name)), default) =:= default andalso
        not couch_epi:is_configured(Auth, authenticate, 1) andalso
        not couch_epi:is_configured(Auth, authorize, 1) andalso
        not couch_epi:is_configured(Http, before_request, 1) andalso
        not couch_epi:is_configured(Http, before_response, 4);
supported(_) ->
    false.

admitted_ops(Name, Ctx, Doc) ->
    try fabric_util:get_db(Name, [{user_ctx, Ctx}]) of
        {ok, Db} ->
            try
                case couch_db:is_system_db(Db) of
                    true -> throw(unavailable);
                    false -> operations(Db, Doc, [<<"submit_document">>])
                end
            after
                couch_db:close(Db)
            end
    catch
        throw:{forbidden, <<"You are not allowed to access this db.">>} ->
            chttpd_additional_reader:with_granted_shard(
                Name,
                Ctx,
                unavailable,
                fun(Db) -> operations(Db, Doc, []) end
            )
    end.

operations(Db, Doc, Write) ->
    Index =
        case chttpd_handlers:db_handler(<<"_all_docs">>, default) of
            default -> [<<"list_documents">>];
            _ -> []
        end,
    case Doc of
        [First | _] when First =/= $_ ->
            Id = list_to_binary(Doc),
            try couch_db:validate_docid(Db, Id) of
                ok ->
                    case chttpd_handlers:db_handler(Id, default) of
                        default -> Index ++ [<<"read_document">>, <<"read_attachment">> | Write];
                        _ -> Index
                    end
            catch
                throw:{illegal_docid, _} -> Index;
                throw:{illegal_partition, _} -> Index
            end;
        _ ->
            Index
    end.

unavailable(Req) ->
    reply(Req, 404, {[{error, <<"not_found">>}]}).

reply(Req, Status, Body) ->
    Headers = [{"Cache-Control", "private, no-store"}, {"Content-Type", "application/json"}],
    chttpd:send_response(Req, Status, Headers, jiffy:encode(Body)).
