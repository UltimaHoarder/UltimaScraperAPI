from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from ultima_scraper_api.apis.onlyfans.classes.extras import AuthDetails
from ultima_scraper_api.apis.onlyfans.classes.websocket import (
    websocket as websocket_module,
)
from ultima_scraper_api.apis.onlyfans.classes.websocket.websocket import (
    OnlyFansWebSocket,
)


def _auth(*, token: str = "old-token", url: str = "wss://example.test/ws") -> Any:
    """A stand-in auth model: only what the socket reads, so typed as Any."""
    return SimpleNamespace(
        user=SimpleNamespace(ws_auth_token=token, ws_url=url),
        auth_session=SimpleNamespace(json_request=AsyncMock()),
        get_auth_details=lambda: AuthDetails(
            cookie="auth_id=1; sess=session",
            user_agent="pytest-agent",
        ),
    )


@pytest.mark.asyncio
async def test_connect_uses_type_only_auth_without_runtime_name_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth = _auth()
    socket = SimpleNamespace(send=AsyncMock())
    connect = AsyncMock(return_value=socket)
    websocket = OnlyFansWebSocket(auth)

    monkeypatch.setattr(websocket_module.websockets, "connect", connect)
    monkeypatch.setattr(websocket, "_refresh_ws_credentials", AsyncMock())
    monkeypatch.setattr(websocket, "_start_heartbeat", lambda: None)

    await websocket.connect()

    connect.assert_awaited_once_with(
        "wss://example.test/ws",
        user_agent_header="pytest-agent",
        additional_headers=[
            (
                "Cookie",
                ("auth_id=1; sess=session; auth_hash=; auth_uniq_1=; "
                "auth_uid_1=; aws-waf-token=;"),
            )
        ],
        compression="deflate",
        ping_interval=None,
        ping_timeout=None,
    )
    socket.send.assert_awaited_once_with(
        json.dumps({"act": "connect", "token": "old-token"})
    )


@pytest.mark.asyncio
async def test_disconnect_handles_connection_closed_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth = _auth()
    websocket = OnlyFansWebSocket(auth)
    socket = SimpleNamespace(
        send=AsyncMock(),
        close=AsyncMock(side_effect=websocket_module.websockets.ConnectionClosed(None, None)),
        state=websocket_module.State.OPEN,
    )
    monkeypatch.setattr(
        websocket_module.websockets, "connect", AsyncMock(return_value=socket)
    )
    monkeypatch.setattr(websocket, "_refresh_ws_credentials", AsyncMock())
    monkeypatch.setattr(websocket, "_start_heartbeat", lambda: None)
    await websocket.connect()
    assert websocket.is_connected

    # Should not raise exception
    await websocket.disconnect()
    assert not websocket.is_connected


@pytest.mark.asyncio
async def test_connect_refreshes_ws_credentials_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth = _auth()
    auth.auth_session.json_request.return_value = {
        "wsAuthToken": "fresh-token",
        "wsUrl": "wss://example.test/fresh",
    }
    websocket = OnlyFansWebSocket(auth)
    socket = SimpleNamespace(send=AsyncMock())
    connect = AsyncMock(return_value=socket)
    monkeypatch.setattr(websocket_module.websockets, "connect", connect)
    monkeypatch.setattr(websocket, "_start_heartbeat", lambda: None)

    await websocket.connect()

    auth.auth_session.json_request.assert_awaited_once()
    assert auth.user.ws_auth_token == "fresh-token"
    assert auth.user.ws_url == "wss://example.test/fresh"
    # The socket opens with the refreshed URL and token.
    assert connect.await_args is not None
    assert connect.await_args.args == ("wss://example.test/fresh",)
    socket.send.assert_awaited_once_with(
        json.dumps({"act": "connect", "token": "fresh-token"})
    )
