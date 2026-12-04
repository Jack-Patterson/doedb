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

-module(couch_security_admin_tests).

-include_lib("eunit/include/eunit.hrl").
-include_lib("couch/include/couch_db.hrl").

security_admin_test_() ->
    Security =
        {[
            {<<"admins">>,
                {[
                    {<<"names">>, [<<"alice">>]},
                    {<<"roles">>, [<<"operators">>]}
                ]}},
            {<<"members">>, {[{<<"roles">>, [<<"staff">>]}]}}
        ]},
    Cases = [
        {<<"alice">>, [], Security, true},
        {<<"bob">>, [<<"staff">>, <<"operators">>], Security, true},
        {<<"bob">>, [<<"staff">>], Security, false},
        {null, [], Security, false},
        {<<"alice">>, [], {[]}, false},
        {<<"root">>, [<<"_admin">>], {[]}, true}
    ],
    [
        ?_assertEqual(
            Expected,
            couch_db:is_security_admin(
                #user_ctx{name = Name, roles = Roles}, Sec
            )
        )
     || {Name, Roles, Sec, Expected} <- Cases
    ].
