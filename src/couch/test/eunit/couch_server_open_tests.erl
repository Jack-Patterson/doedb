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

-module(couch_server_open_tests).

% Test engine callbacks. The real engine still acquires and drops its monitor.
-export([incref/1, decref/1]).

-include_lib("couch/include/couch_eunit.hrl").
-include_lib("couch/include/couch_db.hrl").
-include("../src/couch_db_int.hrl").
-include("../src/couch_server_int.hrl").

incref({Db, AfterIncref}) ->
    {ok, Acquired} = couch_db:incref(Db),
    AfterIncref(),
    {ok, Acquired}.

decref(Acquired) ->
    couch_db:close(Acquired).

open_handle_recheck_test_() ->
    {setup, fun test_util:start_couch/0, fun test_util:stop/1, [
        {atom_to_list(State), fun() -> check_open(State) end}
     || State <- [same_pid, locked, missing, replaced, initially_locked, initially_missing]
    ]}.

check_open(State) ->
    with_temp_db(fun(Old) ->
        with_temp_db(fun(New) ->
            check_open(State, ?tempdb(), Old, New)
        end)
    end).

with_temp_db(Fun) ->
    {ok, Db} = couch_db:create(?tempdb(), []),
    try
        Fun(Db)
    after
        ok = couch_db:close(Db),
        ok = couch_server:delete(couch_db:name(Db), [])
    end.

check_open(State, Name, Old, New) ->
    % Name has no backing file. Only its cache row changes. The two real
    % databases keep their names and lifetimes throughout the test.
    Before = caller_monitors(),
    OldEntry = #entry{
        name = Name, db = Old, pid = couch_db:get_pid(Old), lock = unlocked, db_options = []
    },
    NewEntry = OldEntry#entry{db = New, pid = couch_db:get_pid(New)},
    AfterIncref = fun() ->
        ?assertMatch([{process, _}], caller_monitors() -- Before),
        write_entry(Name, entry_after_incref(State, OldEntry, NewEntry))
    end,
    Cached = OldEntry#entry{db = Old#db{engine = {?MODULE, {Old, AfterIncref}}}},
    try
        write_entry(Name, initial_entry(State, Cached)),
        Result = couch_server:open(Name, []),
        try
            check_result(State, Result, Old, New, Before)
        after
            case Result of
                {ok, Opened} -> ok = couch_db:close(Opened);
                _ -> ok
            end
        end,
        ?assertEqual(Before, caller_monitors())
    after
        write_entry(Name, missing)
    end.

initial_entry(initially_missing, _) -> missing;
initial_entry(initially_locked, Entry) -> Entry#entry{lock = locked};
initial_entry(_, Entry) -> Entry.

% Switching back to the ordinary engine under the same PID lets the returned
% handle distinguish a successful fast lookup from a second open via the server.
entry_after_incref(same_pid, Old, _) -> Old;
entry_after_incref(locked, Old, _) -> Old#entry{lock = locked};
entry_after_incref(missing, _, _) -> missing;
entry_after_incref(replaced, _, New) -> New;
% For an initially locked row, incref happens only after the server replies.
% Removing the row at that point must not invalidate an already serialized open.
entry_after_incref(initially_locked, _, _) -> missing.

write_entry(Name, Entry) ->
    Table = couch_server:couch_dbs(Name),
    % The cache is protected. Execute the fixture update in its owning process.
    sys:replace_state(couch_server:couch_server(Name), fun(Server) ->
        case Entry of
            missing -> ets:delete(Table, Name);
            _ -> ets:insert(Table, Entry)
        end,
        Server
    end).

check_result(State, Result, _, _, _) when State =:= missing; State =:= initially_missing ->
    ?assertEqual({not_found, no_db_file}, Result);
check_result(State, {ok, Db}, Old, New, Before) ->
    {Engine, _} = Db#db.engine,
    Expected =
        case State of
            replaced -> New;
            _ -> Old
        end,
    ?assertEqual(couch_db:get_pid(Expected), couch_db:get_pid(Db)),
    case State of
        same_pid -> ?assertEqual(?MODULE, Engine);
        initially_locked -> ?assertEqual(?MODULE, Engine);
        _ -> ?assertEqual(element(1, Expected#db.engine), Engine)
    end,
    ?assertMatch([{process, _}], caller_monitors() -- Before).

caller_monitors() ->
    {monitors, Monitors} = process_info(self(), monitors),
    lists:sort(Monitors).
