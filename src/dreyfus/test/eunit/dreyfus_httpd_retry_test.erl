% Licensed under the Apache License, Version 2.0 (the "License"); you may not
% use this file except in compliance with the License. You may obtain a copy of
% the License at
%
% http://www.apache.org/licenses/LICENSE-2.0
%
% Unless required by applicable law or agreed to in writing, software
% distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
% WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
% License for the specific language governing permissions and limitations under
% the License.

-module(dreyfus_httpd_retry_test).

-include_lib("couch/include/couch_db.hrl").
-include_lib("eunit/include/eunit.hrl").

search_retry_test_() ->
    {setup, fun setup/0, fun cleanup/1, [
        fun returns_hits_after_normal_close/0,
        fun stops_at_retry_limit/0
    ]}.

setup() ->
    Context = test_util:start(?MODULE),
    meck:new([chttpd, dreyfus, dreyfus_fabric_search], [passthrough]),
    meck:expect(dreyfus, available, fun() -> true end),
    meck:expect(chttpd, send_error, fun(_, Reason) -> {error, Reason} end),
    meck:expect(chttpd, send_json, fun(_, Code, Body) -> {Code, Body} end),
    meck:expect(config, get, fun
        ("dreyfus", "retry_limit", _) -> "0";
        (_, _, Default) -> Default
    end),
    Context.

cleanup(Context) ->
    meck:unload([chttpd, dreyfus, dreyfus_fabric_search]),
    test_util:stop(Context).

returns_hits_after_normal_close() ->
    Replies = [normal_close(), {ok, nil, 0, []}],
    ?assertEqual({200, {[{total_rows, 0}, {bookmark, null}, {rows, []}]}}, search(Replies)),
    ?assertEqual(2, attempts()).

stops_at_retry_limit() ->
    % The existing count starts at zero and stops once it exceeds the limit.
    Replies = [normal_close(), normal_close(), {ok, nil, 0, []}],
    ?assertEqual({error, timeout}, search(Replies)),
    ?assertEqual(2, attempts()).

normal_close() ->
    {error, {{normal, {gen_server, call, []}}, []}}.

search(Replies) ->
    meck:expect(dreyfus_fabric_search, go, 4, meck:seq(Replies)),
    meck:reset(dreyfus_fabric_search),
    Req = #httpd{
        method = 'GET',
        path_parts = [<<"db">>, <<"_design">>, <<"d">>, <<"_search">>, <<"s">>],
        qs = [{"q", "label:apple"}]
    },
    {ok, Db} = couch_db:clustered_db(<<"db">>, []),
    dreyfus_httpd:handle_search_req(Req, Db, #doc{id = <<"_design/d">>}).

attempts() ->
    meck:num_calls(dreyfus_fabric_search, go, ['_', '_', '_', '_']).
