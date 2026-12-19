def test_personal_tokens_get_delete_and_connected_apps_dont(migrate_to, user):
    old = migrate_to(("accounts", "0016_token_collection_ids"))
    ApiToken = old.get_model("accounts", "ApiToken")
    OAuthClient = old.get_model("accounts", "OAuthClient")
    every = ["read", "capture", "edit", "publish"]
    personal = ApiToken.objects.create(
        owner_id=user.id, name="Script", prefix="a", key_hash="a", permissions=every
    )
    app = ApiToken.objects.create(
        owner_id=user.id,
        name="Claude",
        prefix="b",
        key_hash="b",
        client=OAuthClient.objects.create(name="Claude"),
        permissions=every,
    )

    new = migrate_to(("accounts", "0017_personal_tokens_can_delete"))
    tokens = new.get_model("accounts", "ApiToken").objects

    assert tokens.get(id=personal.id).permissions == [*every, "delete"]
    assert tokens.get(id=app.id).permissions == every


def test_existing_users_hear_about_the_next_version(migrate_to, user):
    old = migrate_to(("accounts", "0017_personal_tokens_can_delete"))
    old.get_model("accounts", "Profile").objects.create(user_id=user.id)

    new = migrate_to(("accounts", "0018_profile_seen_version"))
    profile = new.get_model("accounts", "Profile").objects.get(user_id=user.id)

    assert profile.seen_version == "1.3.0"
