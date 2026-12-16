import base64
import hashlib
import json
from datetime import timedelta
from importlib import import_module
from urllib.parse import parse_qs, urlsplit

import pytest
from django.apps import apps as django_apps
from django.test import Client
from django.utils import timezone

from apps.accounts.models import ApiToken, AuthorizationCode, OAuthClient
from apps.items.models import Collection

REDIRECT = "https://chatgpt.com/connector/oauth/callback"
VERIFIER = "a-long-random-pkce-verifier-from-the-client-0123456789"
PING = {"jsonrpc": "2.0", "id": 1, "method": "ping"}


def challenge(verifier):
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


@pytest.fixture
def anonymous():
    return Client(enforce_csrf_checks=True)


@pytest.fixture
def browser(user):
    """The user's browser, signed in to BrainBro."""
    client = Client()
    client.force_login(user)
    return client


def register(client, **metadata):
    body = {
        "redirect_uris": [REDIRECT],
        "client_name": "ChatGPT",
        "token_endpoint_auth_method": "none",
    } | metadata
    return client.post(
        "/api/auth/oauth/register/", json.dumps(body), content_type="application/json"
    )


def authorization(client_id, **params):
    return {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "code_challenge": challenge(VERIFIER),
        "code_challenge_method": "S256",
        "state": "xyz",
        "resource": "http://testserver/api/mcp",
        "scope": "brainbro",
    } | params


def allow(browser, client_id, permissions=("read", "capture", "edit"), **params):
    """The user presses Allow; returns the query the app gets back."""
    response = browser.post(
        "/api/auth/oauth/authorize/",
        {
            **authorization(client_id, **params),
            "allow": True,
            "permissions": list(permissions),
        },
        content_type="application/json",
    )
    assert response.status_code == 200, response.json()
    redirect = urlsplit(response.json()["redirect_to"])
    assert f"{redirect.scheme}://{redirect.netloc}{redirect.path}" == REDIRECT
    return {key: value[0] for key, value in parse_qs(redirect.query).items()}


def swap(client, client_id, code, verifier=VERIFIER, headers=None, **extra):
    return client.post(
        "/api/auth/oauth/token/",
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "client_id": client_id,
            "code_verifier": verifier,
            "resource": "http://testserver/api/mcp",
        }
        | extra,
        headers=headers,
    )


def connect(anonymous, browser):
    """The whole sign-in: returns the token response."""
    client_id = register(anonymous).json()["client_id"]
    code = allow(browser, client_id)["code"]
    response = swap(anonymous, client_id, code)
    assert response.status_code == 200, response.json()
    return client_id, response.json()


def mcp(key, path="/api/mcp"):
    return Client().post(
        path,
        json.dumps(PING),
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Bearer {key}",
    )


# Discovery


@pytest.mark.django_db
@pytest.mark.parametrize(
    "path",
    [
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/api/mcp",
        "/.well-known/oauth-protected-resource/api/mcp/",
    ],
)
def test_the_mcp_endpoint_names_its_authorization_server(anonymous, path):
    metadata = anonymous.get(path).json()
    assert metadata["resource"] == "http://testserver/api/mcp"
    assert metadata["authorization_servers"] == ["http://testserver"]


@pytest.mark.django_db
def test_the_authorization_server_lists_its_endpoints(anonymous):
    metadata = anonymous.get("/.well-known/oauth-authorization-server").json()

    assert metadata["issuer"] == "http://testserver"
    assert metadata["authorization_endpoint"] == "http://testserver/oauth/authorize"
    assert metadata["code_challenge_methods_supported"] == ["S256"]
    assert metadata["revocation_endpoint"] == "http://testserver/api/auth/oauth/revoke/"
    assert metadata["revocation_endpoint_auth_methods_supported"] == [
        "none",
        "client_secret_post",
        "client_secret_basic",
    ]
    for endpoint in ("token_endpoint", "registration_endpoint", "revocation_endpoint"):
        # There, and answering in OAuth terms.
        path = urlsplit(metadata[endpoint]).path
        assert "error" in anonymous.post(path, {}).json()


# Registration


@pytest.mark.django_db
def test_an_app_registers_itself(anonymous):
    response = register(anonymous)

    assert response.status_code == 201
    registered = response.json()
    assert registered["redirect_uris"] == [REDIRECT]
    assert "client_secret" not in registered
    assert OAuthClient.objects.get(id=registered["client_id"]).name == "ChatGPT"


@pytest.mark.django_db
def test_an_app_can_ask_for_a_secret(anonymous):
    registered = register(anonymous, token_endpoint_auth_method="client_secret_post")
    secret = registered.json()["client_secret"]
    client = OAuthClient.objects.get()
    assert client.secret_hash == ApiToken.hash(secret)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "uris", [["http://evil.example/callback"], ["https://a.b/c#frag"], []]
)
def test_return_addresses_must_be_https_or_local(anonymous, uris):
    response = register(anonymous, redirect_uris=uris)
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_redirect_uri"


@pytest.mark.django_db
def test_local_apps_can_come_back_over_http(anonymous):
    response = register(anonymous, redirect_uris=["http://localhost:33418/callback"])
    assert response.status_code == 201


# Authorization


def test_the_page_shows_who_asks_and_where_it_goes_back(anonymous, browser):
    client_id = register(anonymous).json()["client_id"]

    response = browser.get("/api/auth/oauth/authorize/", authorization(client_id))

    assert response.json() == {
        "client_name": "ChatGPT",
        "redirect_host": "chatgpt.com",
        "local": False,
        "logo": "chatgpt",
    }


@pytest.mark.django_db
def test_allowing_needs_the_user_signed_in(anonymous):
    client_id = register(anonymous).json()["client_id"]
    response = anonymous.get("/api/auth/oauth/authorize/", authorization(client_id))
    assert response.status_code == 403


@pytest.mark.parametrize(
    "params",
    [
        {"redirect_uri": "https://evil.example/callback"},
        {"client_id": "00000000-0000-0000-0000-000000000000"},
        {"client_id": "not-a-uuid"},
        {"code_challenge_method": "plain"},
        {"code_challenge": ""},
        {"resource": "https://other.example/mcp"},
    ],
)
def test_bad_requests_are_refused_without_going_back(anonymous, browser, params):
    client_id = register(anonymous).json()["client_id"]
    response = browser.get(
        "/api/auth/oauth/authorize/", authorization(client_id) | params
    )
    assert response.status_code == 400


def test_allowing_sends_a_code_back_with_the_state(anonymous, browser):
    client_id = register(anonymous).json()["client_id"]

    answer = allow(browser, client_id)

    assert answer["state"] == "xyz"
    assert answer["iss"] == "http://testserver"
    assert AuthorizationCode.objects.get().code_hash == ApiToken.hash(answer["code"])


def test_cancelling_tells_the_app(anonymous, browser):
    client_id = register(anonymous).json()["client_id"]
    response = browser.post(
        "/api/auth/oauth/authorize/",
        {**authorization(client_id), "allow": False},
        content_type="application/json",
    )
    answer = parse_qs(urlsplit(response.json()["redirect_to"]).query)
    assert answer["error"] == ["access_denied"]
    assert not AuthorizationCode.objects.exists()


# Tokens


def test_the_code_becomes_a_token_for_the_mcp_server(anonymous, browser, user):
    _, tokens = connect(anonymous, browser)

    assert tokens["token_type"] == "Bearer"
    assert tokens["expires_in"] == 3600
    token = ApiToken.objects.get(owner=user)
    assert (token.name, token.client.name) == ("ChatGPT", "ChatGPT")
    assert mcp(tokens["access_token"]).json()["result"] == {}
    assert mcp(tokens["access_token"], "/api/mcp/").status_code == 200


def test_token_responses_are_never_cached(anonymous, browser):
    client_id = register(anonymous).json()["client_id"]
    code = allow(browser, client_id)["code"]
    response = swap(anonymous, client_id, code)
    assert response["Cache-Control"] == "no-store"


def test_a_connected_app_only_gets_the_mcp_server(anonymous, browser):
    _, tokens = connect(anonymous, browser)
    response = Client().get(
        "/api/items/", HTTP_AUTHORIZATION=f"Bearer {tokens['access_token']}"
    )
    assert response.status_code == 403


def test_a_code_works_once(anonymous, browser):
    client_id = register(anonymous).json()["client_id"]
    code = allow(browser, client_id)["code"]

    assert swap(anonymous, client_id, code).status_code == 200
    response = swap(anonymous, client_id, code)

    assert response.status_code == 400
    assert response.json()["error"] == "invalid_grant"


def test_the_pkce_verifier_must_match(anonymous, browser):
    client_id = register(anonymous).json()["client_id"]
    code = allow(browser, client_id)["code"]
    response = swap(anonymous, client_id, code, verifier="someone-else-s-verifier")
    assert response.json()["error"] == "invalid_grant"
    assert not ApiToken.objects.exists()


def test_a_code_is_for_the_app_that_asked(anonymous, browser):
    client_id = register(anonymous).json()["client_id"]
    other_id = register(anonymous).json()["client_id"]
    code = allow(browser, client_id)["code"]
    assert swap(anonymous, other_id, code).json()["error"] == "invalid_grant"


def test_an_expired_code_is_refused(anonymous, browser):
    client_id = register(anonymous).json()["client_id"]
    code = allow(browser, client_id)["code"]
    AuthorizationCode.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    assert swap(anonymous, client_id, code).json()["error"] == "invalid_grant"


def test_tokens_are_only_for_this_mcp_server(anonymous, browser):
    client_id = register(anonymous).json()["client_id"]
    code = allow(browser, client_id)["code"]
    response = swap(anonymous, client_id, code, resource="https://other.example/mcp")
    assert response.json()["error"] == "invalid_target"


def test_an_app_with_a_secret_must_send_it(anonymous, browser):
    registered = register(anonymous, token_endpoint_auth_method="client_secret_basic")
    client_id, secret = (
        registered.json()["client_id"],
        registered.json()["client_secret"],
    )
    code = allow(browser, client_id)["code"]

    assert swap(anonymous, client_id, code).status_code == 401
    code = allow(browser, client_id)["code"]
    basic = base64.b64encode(f"{client_id}:{secret}".encode()).decode()
    response = swap(anonymous, "", code, headers={"Authorization": f"Basic {basic}"})

    assert response.status_code == 200


def test_an_expired_access_token_is_refused(anonymous, browser):
    _, tokens = connect(anonymous, browser)
    ApiToken.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    assert mcp(tokens["access_token"]).status_code == 401


def test_refreshing_replaces_both_tokens(anonymous, browser):
    client_id, tokens = connect(anonymous, browser)

    response = anonymous.post(
        "/api/auth/oauth/token/",
        {
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": client_id,
        },
    )

    fresh = response.json()
    assert response.status_code == 200
    assert mcp(fresh["access_token"]).status_code == 200
    assert mcp(tokens["access_token"]).status_code == 401
    again = anonymous.post(
        "/api/auth/oauth/token/",
        {
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": client_id,
        },
    )
    assert again.json()["error"] == "invalid_grant"
    assert ApiToken.objects.count() == 1


def test_revoking_a_connected_app_disconnects_it(anonymous, browser):
    client_id, tokens = connect(anonymous, browser)
    token = ApiToken.objects.get()

    listed = browser.get("/api/auth/tokens/").json()
    browser.delete(f"/api/auth/tokens/{token.id}/")

    assert listed[0]["connected_app"] is True
    assert mcp(tokens["access_token"]).status_code == 401
    refreshed = anonymous.post(
        "/api/auth/oauth/token/",
        {
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": client_id,
        },
    )
    assert refreshed.json()["error"] == "invalid_grant"


# Revocation (RFC 7009)


def revoke(client, client_id, token, headers=None, **extra):
    return client.post(
        "/api/auth/oauth/revoke/",
        {"token": token, "client_id": client_id} | extra,
        headers=headers,
    )


def refresh(client, client_id, refresh_token, **extra):
    return client.post(
        "/api/auth/oauth/token/",
        {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
        }
        | extra,
    )


def connect_with_secret(anonymous, browser):
    registered = register(
        anonymous, token_endpoint_auth_method="client_secret_post"
    ).json()
    client_id, secret = registered["client_id"], registered["client_secret"]
    code = allow(browser, client_id)["code"]
    response = swap(anonymous, client_id, code, client_secret=secret)
    assert response.status_code == 200, response.json()
    return client_id, secret, response.json()


def assert_disconnected(anonymous, browser, client_id, tokens, **auth):
    assert browser.get("/api/auth/tokens/").json() == []
    assert mcp(tokens["access_token"]).status_code == 401
    refreshed = refresh(anonymous, client_id, tokens["refresh_token"], **auth)
    assert refreshed.json()["error"] == "invalid_grant"


@pytest.mark.parametrize(
    ("kind", "hint"),
    [
        ("refresh_token", "refresh_token"),
        ("access_token", "access_token"),
        ("refresh_token", None),
        # A wrong hint doesn't stop it.
        ("access_token", "refresh_token"),
    ],
)
def test_an_app_disconnects_itself(anonymous, browser, kind, hint):
    client_id, tokens = connect(anonymous, browser)
    extra = {"token_type_hint": hint} if hint else {}

    response = revoke(anonymous, client_id, tokens[kind], **extra)

    assert response.status_code == 200
    assert response["Cache-Control"] == "no-store"
    assert_disconnected(anonymous, browser, client_id, tokens)


@pytest.mark.parametrize("kind", ["refresh_token", "access_token"])
def test_an_app_with_a_secret_disconnects_itself(anonymous, browser, kind):
    client_id, secret, tokens = connect_with_secret(anonymous, browser)

    response = revoke(anonymous, client_id, tokens[kind], client_secret=secret)

    assert response.status_code == 200
    assert_disconnected(anonymous, browser, client_id, tokens, client_secret=secret)


def test_an_app_can_send_its_secret_as_basic_auth_to_revoke(anonymous, browser):
    client_id, secret, tokens = connect_with_secret(anonymous, browser)
    basic = base64.b64encode(f"{client_id}:{secret}".encode()).decode()

    response = revoke(
        anonymous,
        "",
        tokens["refresh_token"],
        headers={"Authorization": f"Basic {basic}"},
    )

    assert response.status_code == 200
    assert ApiToken.objects.count() == 0


@pytest.mark.parametrize("secret", [None, "wrong"])
def test_revoking_needs_the_app_s_secret(anonymous, browser, secret):
    client_id, _, tokens = connect_with_secret(anonymous, browser)
    extra = {"client_secret": secret} if secret else {}

    response = revoke(anonymous, client_id, tokens["refresh_token"], **extra)

    assert response.status_code == 401
    assert response.json()["error"] == "invalid_client"
    assert mcp(tokens["access_token"]).status_code == 200


def test_an_unknown_app_can_t_revoke(anonymous, browser):
    _, tokens = connect(anonymous, browser)

    response = revoke(anonymous, "not-a-client", tokens["refresh_token"])

    assert response.status_code == 401
    assert ApiToken.objects.count() == 1


def test_an_app_can_t_revoke_another_app_s_token(anonymous, browser):
    _, tokens = connect(anonymous, browser)
    other = registered(anonymous)

    for kind in ("refresh_token", "access_token"):
        response = revoke(anonymous, other, tokens[kind])
        assert response.status_code == 200

    assert mcp(tokens["access_token"]).status_code == 200
    assert len(browser.get("/api/auth/tokens/").json()) == 1


def test_an_unknown_or_revoked_token_changes_nothing(anonymous, browser):
    client_id, tokens = connect(anonymous, browser)
    assert revoke(anonymous, client_id, tokens["refresh_token"]).status_code == 200
    _, others = connect(anonymous, browser)

    for token in ("not-a-token", tokens["refresh_token"], tokens["access_token"]):
        assert revoke(anonymous, client_id, token).status_code == 200

    assert mcp(others["access_token"]).status_code == 200


def test_an_app_can_t_revoke_a_personal_token(anonymous, user):
    client_id = registered(anonymous)
    _, key = ApiToken.issue(user, "Laptop")

    assert revoke(anonymous, client_id, key).status_code == 200
    assert ApiToken.objects.count() == 1


@pytest.mark.django_db
def test_revoking_needs_a_token(anonymous):
    response = revoke(anonymous, registered(anonymous), "")

    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"


# Permissions


def registered(client):
    return register(client).json()["client_id"]


def swap_for_token(anonymous, client_id, query):
    response = swap(anonymous, client_id, query["code"])
    assert response.status_code == 200, response.json()
    return response.json()


def test_the_app_gets_what_the_user_chose(anonymous, browser):
    client_id = registered(anonymous)
    query = allow(browser, client_id, permissions=["capture", "read"])

    tokens = swap_for_token(anonymous, client_id, query)

    # The app sees the one scope it asked for, as OAuth clients expect.
    assert tokens["scope"] == "brainbro"
    token = ApiToken.objects.get(client_id=client_id)
    assert token.permissions == ["read", "capture"]


def test_refreshing_keeps_the_permissions(anonymous, browser):
    client_id = registered(anonymous)
    tokens = swap_for_token(
        anonymous, client_id, allow(browser, client_id, permissions=["read"])
    )

    response = anonymous.post(
        "/api/auth/oauth/token/",
        {
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": tokens["refresh_token"],
        },
        content_type="application/json",
    )

    assert response.status_code == 200
    assert ApiToken.objects.get(client_id=client_id).permissions == ["read"]


@pytest.mark.parametrize(
    "permissions",
    [[], ["delete"], ["edit"], ["capture", "publish"], "read"],
)
def test_allowing_needs_a_valid_choice(anonymous, browser, permissions):
    client_id = registered(anonymous)

    response = browser.post(
        "/api/auth/oauth/authorize/",
        {**authorization(client_id), "allow": True, "permissions": permissions},
        content_type="application/json",
    )

    assert response.status_code == 400
    assert not AuthorizationCode.objects.exists()


def test_allowing_has_to_say_what(anonymous, browser):
    client_id = registered(anonymous)

    response = browser.post(
        "/api/auth/oauth/authorize/",
        {**authorization(client_id), "allow": True},
        content_type="application/json",
    )

    assert response.status_code == 400


def test_the_query_cannot_choose_the_permissions(anonymous, browser):
    client_id = registered(anonymous)

    response = browser.post(
        "/api/auth/oauth/authorize/",
        {**authorization(client_id), "allow": False, "permissions": "publish"},
        content_type="application/json",
    )

    assert response.status_code == 200
    assert "error=access_denied" in response.json()["redirect_to"]


def test_the_user_changes_them_later(anonymous, browser):
    client_id = registered(anonymous)
    swap_for_token(anonymous, client_id, allow(browser, client_id))
    token = ApiToken.objects.get(client_id=client_id)

    response = browser.patch(
        f"/api/auth/tokens/{token.id}/",
        {"permissions": ["publish", "read"]},
        content_type="application/json",
    )

    assert response.status_code == 200
    assert response.json()["permissions"] == ["read", "publish"]
    token.refresh_from_db()
    assert token.permissions == ["read", "publish"]


def test_deleting_can_be_allowed_with_reading(anonymous, browser):
    client_id = registered(anonymous)
    swap_for_token(anonymous, client_id, allow(browser, client_id))
    token = ApiToken.objects.get(client_id=client_id)

    response = browser.patch(
        f"/api/auth/tokens/{token.id}/",
        {"permissions": ["delete", "read"]},
        content_type="application/json",
    )

    assert response.status_code == 200
    token.refresh_from_db()
    assert token.permissions == ["read", "delete"]


def test_personal_tokens_keep_them_all(browser, user):
    token, _ = ApiToken.issue(user, "Script")

    response = browser.patch(
        f"/api/auth/tokens/{token.id}/",
        {"permissions": ["read"]},
        content_type="application/json",
    )

    assert response.status_code == 400
    token.refresh_from_db()
    assert token.permissions == ["read", "capture", "edit", "publish", "delete"]


def test_nobody_else_changes_them(anonymous, browser, other_user):
    client_id = registered(anonymous)
    swap_for_token(anonymous, client_id, allow(browser, client_id))
    token = ApiToken.objects.get(client_id=client_id)
    stranger = Client()
    stranger.force_login(other_user)

    response = stranger.patch(
        f"/api/auth/tokens/{token.id}/",
        {"permissions": ["read"]},
        content_type="application/json",
    )

    assert response.status_code == 404
    token.refresh_from_db()
    assert token.permissions == ["read", "capture", "edit"]


# Logos


@pytest.mark.parametrize(
    ("redirect", "logo"),
    [
        ("https://claude.ai/api/mcp/auth_callback", "claude"),
        ("https://claude.com/api/mcp/auth_callback", "claude"),
        ("https://chatgpt.com/connector/oauth/callback", "chatgpt"),
        ("https://www.cursor.com/agents/mcp/oauth/callback", "cursor"),
        ("https://grok.com/callback", "grok"),
        ("http://localhost:8787/callback", ""),
        ("https://claude.ai.evil.example/callback", ""),
        ("https://claude.ai@evil.example/callback", ""),
    ],
)
def test_the_logo_comes_from_where_it_goes_back_to(anonymous, browser, redirect, logo):
    # Whatever it calls itself.
    client_id = register(
        anonymous, client_name="Claude", redirect_uris=[redirect]
    ).json()["client_id"]

    response = browser.get(
        "/api/auth/oauth/authorize/",
        authorization(client_id, redirect_uri=redirect),
    )

    assert response.json()["logo"] == logo


@pytest.mark.parametrize(
    ("redirect", "name", "logo"),
    [
        ("http://127.0.0.1:27890/callback", "Hermes Agent", "hermes"),
        ("http://localhost:27891/callback", "hermes-agent", "hermes"),
        ("http://[::1]:51234/callback", "Hermes Agent", "hermes"),
        ("http://127.0.0.1:27890/callback", "Hermes Agent Pro", ""),
        ("https://hermes.example/callback", "Hermes Agent", ""),
    ],
)
def test_only_a_local_app_is_known_by_its_name(
    anonymous, browser, redirect, name, logo
):
    client_id = register(anonymous, client_name=name, redirect_uris=[redirect]).json()[
        "client_id"
    ]

    response = browser.get(
        "/api/auth/oauth/authorize/",
        authorization(client_id, redirect_uri=redirect),
    )

    assert response.json()["logo"] == logo


@pytest.mark.parametrize(
    ("redirect", "local"),
    [
        ("http://127.0.0.1:27890/callback", True),
        ("http://localhost:8787/callback", True),
        ("https://chatgpt.com/connector/oauth/callback", False),
    ],
)
def test_the_page_says_when_the_app_is_on_this_computer(
    anonymous, browser, redirect, local
):
    client_id = register(anonymous, redirect_uris=[redirect]).json()["client_id"]

    response = browser.get(
        "/api/auth/oauth/authorize/",
        authorization(client_id, redirect_uri=redirect),
    )

    assert response.json()["local"] is local


def test_the_token_remembers_where_it_went_back_to(anonymous, browser):
    client_id = registered(anonymous)
    swap_for_token(anonymous, client_id, allow(browser, client_id))

    assert ApiToken.objects.get(client_id=client_id).redirect_host == "chatgpt.com"


@pytest.mark.parametrize(
    ("uris", "host"),
    [
        (["https://claude.ai/api/mcp/auth_callback"], "claude.ai"),
        # It could have used either, so nobody can say which.
        (["https://www.cursor.com/cb", "http://localhost:8787/cb"], ""),
    ],
)
def test_existing_connections_get_their_only_address(user, uris, host):
    client = OAuthClient.objects.create(name="App", redirect_uris=uris)
    token, _ = ApiToken.issue(user, "App", client=client)
    migration = import_module(
        "apps.accounts.migrations.0012_apitoken_client_app_apitoken_redirect_host"
    )

    migration.fill_redirect_hosts(django_apps, None)

    token.refresh_from_db()
    assert token.redirect_host == host


def test_the_user_can_limit_the_app_to_some_collections(anonymous, browser, user):
    memory = Collection.objects.create(owner=user, name="Hermes memory")
    client_id = registered(anonymous)
    response = browser.post(
        "/api/auth/oauth/authorize/",
        {
            **authorization(client_id),
            "allow": True,
            "permissions": ["read", "capture"],
            "collection_ids": [str(memory.id)],
        },
        content_type="application/json",
    )
    query = dict(parse_qs(urlsplit(response.json()["redirect_to"]).query))

    swap_for_token(anonymous, client_id, {"code": query["code"][0]})

    token = ApiToken.objects.get(client_id=client_id)
    assert token.collection_ids == [str(memory.id)]


def test_an_app_can_t_be_limited_to_someone_else_s_collection(
    anonymous, browser, other_user
):
    theirs = Collection.objects.create(owner=other_user, name="Theirs")
    client_id = registered(anonymous)

    response = browser.post(
        "/api/auth/oauth/authorize/",
        {
            **authorization(client_id),
            "allow": True,
            "permissions": ["read"],
            "collection_ids": [str(theirs.id)],
        },
        content_type="application/json",
    )

    assert response.status_code == 400
    assert not AuthorizationCode.objects.exists()


def test_without_a_choice_the_app_reaches_the_whole_account(anonymous, browser):
    client_id = registered(anonymous)
    swap_for_token(anonymous, client_id, allow(browser, client_id))

    assert ApiToken.objects.get(client_id=client_id).collection_ids is None
