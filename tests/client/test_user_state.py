"""User read-state and notification clients: USER-only, executor path."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

import pytest
from google.auth.credentials import AnonymousCredentials

from chattice.auth import AuthMode
from chattice.capabilities import CapabilityNotSupported, Operation
from chattice.client import Bot
from chattice.testing import FakeChatTransport
from tests.client.test_identity_clients import _creds


def _bot() -> Bot:
    return Bot(credentials=_creds(), transport=FakeChatTransport(credentials=_creds()))


async def _record_executor(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[Operation, AuthMode]]:
    executed: list[tuple[Operation, AuthMode]] = []

    async def fake_execute(
        self: object,
        operation: Operation,
        *,
        identity: AuthMode,
        call: object,
        config: object,
    ) -> object:
        executed.append((operation, identity))
        return None

    monkeypatch.setattr(
        "chattice.client.executor.OperationExecutor.execute", fake_execute
    )
    return executed


async def test_read_state_get_goes_through_executor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executed = await _record_executor(monkeypatch)
    await _bot().user.users.read_state.get("spaces/A")

    assert executed == [(Operation.SPACE_READ_STATE_GET, AuthMode.USER)]


async def test_read_state_update_builds_timestamp_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _RecordingClient:
        def __init__(self, **kwargs: object) -> None:
            self.calls: list[tuple[object, object]] = []

        async def update_space_read_state(self, **kw: object) -> None:
            self.calls.append((kw.get("space_read_state"), kw.get("update_mask")))

    monkeypatch.setattr("chattice.client.bot.ChatServiceAsyncClient", _RecordingClient)
    bot = Bot(
        app_credentials_provider=lambda: _creds(),
        user_credentials_provider=lambda: _user_creds(),
        transport=FakeChatTransport(credentials=_creds()),
    )
    moment = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

    await bot.user.users.read_state.update("spaces/A", last_read_time=moment)

    user_client = cast(Any, bot._user_client)
    state, mask = user_client.calls[0]
    # Google names the resource under the calling user.
    assert state.name == "users/me/spaces/A/spaceReadState"
    assert state.last_read_time == moment
    assert list(mask.paths) == ["last_read_time"]


async def test_thread_read_state_get_goes_through_executor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executed = await _record_executor(monkeypatch)
    await _bot().user.users.thread_read_state.get("spaces/A/threads/T")

    assert executed == [(Operation.THREAD_READ_STATE_GET, AuthMode.USER)]


async def test_notification_get_goes_through_executor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executed = await _record_executor(monkeypatch)
    await _bot().user.users.notification_setting.get("spaces/A")

    assert executed == [(Operation.NOTIFICATION_SETTING_GET, AuthMode.USER)]


async def test_notification_update_goes_through_executor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executed = await _record_executor(monkeypatch)
    from google.apps.chat_v1.types.space_notification_setting import (
        SpaceNotificationSetting,
    )

    setting = SpaceNotificationSetting(name="spaces/A")
    await _bot().user.users.notification_setting.update(
        "spaces/A", setting=setting, update_mask=["mute_setting"]
    )

    assert executed == [(Operation.NOTIFICATION_SETTING_UPDATE, AuthMode.USER)]


async def test_app_identity_is_rejected_at_preflight() -> None:
    bot = _bot()

    with pytest.raises(CapabilityNotSupported):
        await bot.app.users.read_state.get("spaces/A")


class _UserCredentials(AnonymousCredentials):
    """Authorized-user stand-in: a refresh_token classifies as USER."""

    def __init__(self) -> None:
        super().__init__()  # type: ignore[no-untyped-call]
        self.refresh_token = "rt"


def _user_creds() -> AnonymousCredentials:
    return _UserCredentials()


def test_per_user_resource_names_follow_google_patterns() -> None:
    from chattice.client._names import _user_space_state, _user_thread_read_state
    from chattice.client.errors import ChatAPIError
    from chattice.events import SpaceRef, ThreadRef

    assert _user_space_state("A", "spaceReadState") == (
        "users/me/spaces/A/spaceReadState"
    )
    assert _user_space_state(SpaceRef(name="spaces/A"), "spaceNotificationSetting") == (
        "users/me/spaces/A/spaceNotificationSetting"
    )
    # A full resource name of the right kind is kept as given.
    full = "users/123/spaces/A/spaceReadState"
    assert _user_space_state(full, "spaceReadState") == full
    with pytest.raises(ChatAPIError):
        _user_space_state(full, "spaceNotificationSetting")

    thread = "spaces/A/threads/T"
    expected = "users/me/spaces/A/threads/T/threadReadState"
    assert _user_thread_read_state(thread) == expected
    assert _user_thread_read_state(ThreadRef(name=thread)) == expected
    assert _user_thread_read_state(expected) == expected
    with pytest.raises(ChatAPIError):
        _user_thread_read_state("spaces/A")


async def test_notification_update_does_not_mutate_the_callers_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from google.apps.chat_v1.types.space_notification_setting import (
        SpaceNotificationSetting,
    )

    await _record_executor(monkeypatch)
    setting = SpaceNotificationSetting()

    await _bot().user.users.notification_setting.update(
        "spaces/A", setting=setting, update_mask=["mute_setting"]
    )

    assert setting.name == ""


async def test_thread_update_uses_user_state_and_mask(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[dict[str, Any]] = []

    class RecordingClient:
        def __init__(self, **kwargs: object) -> None:
            pass

        async def update_thread_read_state(self, **kw: Any) -> Any:
            requests.append(kw)
            return kw["thread_read_state"]

    monkeypatch.setattr("chattice.client.bot.ChatServiceAsyncClient", RecordingClient)
    bot = Bot(
        app_credentials_provider=lambda: _creds(),
        user_credentials_provider=lambda: _user_creds(),
        transport=FakeChatTransport(credentials=_creds()),
    )
    moment = datetime(2026, 1, 2, tzinfo=UTC)
    result = await bot.user.users.thread_read_state.update(
        "spaces/A/threads/B", last_read_time=moment
    )
    assert result.name == "users/me/spaces/A/threads/B/threadReadState"
    assert result.last_read_time == moment
    assert list(requests[0]["update_mask"].paths) == ["last_read_time"]


async def test_thread_update_rejects_app_and_invalid_times() -> None:
    bot = _bot()
    with pytest.raises(CapabilityNotSupported):
        await bot.app.users.thread_read_state.update(
            "spaces/A/threads/B", last_read_time=datetime.now(UTC)
        )
    for moment in [datetime(2026, 1, 1), datetime(1969, 12, 31, tzinfo=UTC)]:
        with pytest.raises(ValueError, match="last_read_time"):
            await bot.user.users.thread_read_state.update(
                "spaces/A/threads/B", last_read_time=moment
            )
