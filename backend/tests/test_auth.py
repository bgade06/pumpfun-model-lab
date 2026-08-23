"""Pure identity and role-policy checks."""

from uuid import uuid4

from pumpfun_intelligence.auth.service import Principal, api_key_digest, generate_api_key


def test_api_keys_are_opaque_and_only_digests_are_stable() -> None:
    key = generate_api_key()

    assert key.startswith("pfmvp_")
    assert len(api_key_digest(key)) == 64
    assert api_key_digest(key) == api_key_digest(key)
    assert api_key_digest(key) != api_key_digest(generate_api_key())


def test_viewers_are_read_only() -> None:
    viewer = Principal(
        user_id=uuid4(),
        workspace_id=uuid4(),
        role="viewer",
        api_key_id=uuid4(),
    )
    member = Principal(
        user_id=uuid4(),
        workspace_id=uuid4(),
        role="member",
        api_key_id=uuid4(),
    )

    assert viewer.can_write is False
    assert member.can_write is True
