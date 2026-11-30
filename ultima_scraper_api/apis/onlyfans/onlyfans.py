import asyncio
import logging
from collections.abc import Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import httpx

from ultima_scraper_api.apis.api_streamliner import StreamlinedAPI
from ultima_scraper_api.apis.onlyfans.classes.chat_model import ChatModel
from ultima_scraper_api.apis.onlyfans.classes.extras import (
    AuthDetails,
    ContentTypeTransformer,
)
from ultima_scraper_api.apis.onlyfans.classes.hightlight_model import HighlightModel
from ultima_scraper_api.apis.onlyfans.classes.mass_message_model import MassMessageModel
from ultima_scraper_api.apis.onlyfans.classes.message_model import MessageModel
from ultima_scraper_api.apis.onlyfans.classes.post_model import PostModel
from ultima_scraper_api.apis.onlyfans.classes.story_model import StoryModel
from ultima_scraper_api.apis.onlyfans.urls import APIRoutes
from ultima_scraper_api.config import UltimaScraperAPIConfig
from ultima_scraper_api.managers.websocket_manager import WebSocketManager

if TYPE_CHECKING:
    import ultima_scraper_api
    from ultima_scraper_api.apis.onlyfans.classes.auth_model import OnlyFansAuthModel
    from ultima_scraper_api.apis.onlyfans.classes.user_model import UserModel

logger = logging.getLogger(__name__)


class DynamicRulesModel:
    def __init__(self, data: dict[str, Any]) -> None:
        self.static_param: str = data["static_param"]
        self.format: str = data["format"]
        self.checksum_indexes: list[int] = data["checksum_indexes"]
        self.checksum_constants: list[int] = data["checksum_constants"]
        self.checksum_constant: int = data["checksum_constant"]
        self.app_token: str = data["app_token"]
        self.remove_headers: list[str] = data["remove_headers"]

    def load_from_dict(self, data: dict[str, Any]) -> None:
        self.static_param = data["static_param"]
        self.format = data["format"]
        self.checksum_indexes = data["checksum_indexes"]
        self.checksum_constants = data["checksum_constants"]
        self.checksum_constant = data["checksum_constant"]
        self.app_token = data["app_token"]
        self.remove_headers = data["remove_headers"]


class OnlyFansAPI(StreamlinedAPI):
    def __init__(
        self,
        config: UltimaScraperAPIConfig | None = None,
        websocket_manager: WebSocketManager | None = None,
    ) -> None:
        if config is None:
            config = UltimaScraperAPIConfig()
        self.site_name: Literal["OnlyFans"] = "OnlyFans"
        site_settings = config.site_apis.get_settings(self.site_name)
        dynamic_rules_url = site_settings.dynamic_rules_url
        while True:
            try:
                dynamic_rules = httpx.get(dynamic_rules_url, timeout=300).json()
                self.dynamic_rules = DynamicRulesModel(dynamic_rules)
                break
            except httpx.RequestError:
                continue
        StreamlinedAPI.__init__(self, self, config)
        self.auths: dict[int, OnlyFansAuthModel] = {}
        self.api_routes = APIRoutes()

        # Store WebSocket manager (passed from UltimaScraperAPI)
        self.websocket_manager = (
            websocket_manager if websocket_manager else WebSocketManager(config=config)
        )

        # Initialize Redis if enabled in config
        self._setup_redis()

        # Import and store site-specific WebSocket implementation class
        from ultima_scraper_api.apis.onlyfans.classes.websocket.websocket import (
            OnlyFansWebSocket,
        )

        self.websocket_impl_class = OnlyFansWebSocket

        from ultima_scraper_api.apis.onlyfans.authenticator import OnlyFansAuthenticator

        self.authenticator = OnlyFansAuthenticator

    def _setup_redis(self) -> None:
        """Initialize Redis manager if enabled in config."""
        try:
            redis_config = self.config.settings.redis

            if redis_config.enabled:
                from ultima_scraper_api.managers.redis import (
                    get_redis,
                    initialize_redis,
                )

                # Check if Redis is already initialized
                if not get_redis():
                    # Initialize Redis manager (doesn't connect yet)
                    initialize_redis(redis_config)

        except Exception as e:
            # Don't crash if Redis initialization fails
            logger.warning(f"Failed to initialize Redis: {e}", exc_info=True)

    def find_auth(self, identifier: int):
        return self.auths.get(identifier)

    def find_user(self, identifier: int | str):
        users: list[UserModel] = []
        for auth in self.auths.values():
            user = auth.find_user(identifier)
            if user:
                users.append(user)
        return users

    def _create_auth_ignoring_errors(
        self,
        authenticator: Any,
        auth_details: AuthDetails,
        auth_json: dict[str, Any],
    ):
        auth_id = int(auth_json["id"])
        username = str(auth_json.get("username") or f"u{auth_id}")
        auth_details.id = auth_id
        auth_details.username = username
        auth_details.active = True
        authenticator.__raw__ = {
            "id": auth_id,
            "username": username,
            "name": username,
            "isAuth": False,
        }
        authed = authenticator.create_auth()
        self.add_auth(authed)
        return authed

    async def login(
        self,
        auth_json: dict[str, Any] | None = None,
        curl_string: str | None = None,
        guest: bool = False,
        ignore_auth_errors: bool = False,
        guest_session_key: str | None = None,
    ):
        from ultima_scraper_api.apis.onlyfans.authenticator import (
            extract_auth_details_from_curl,
        )

        if auth_json is None:
            auth_json = {}
        authed = None
        if auth_json:
            authed = self.find_auth(auth_json["id"])
        if not authed:
            # Create auth details from curl or json
            if curl_string:
                temp_auth_details = extract_auth_details_from_curl(curl_string)
            else:
                temp_auth_details = self.create_auth_details(auth_json)

            # Create authenticator only once
            visitor_options = (
                {"guest_session_key": guest_session_key}
                if guest_session_key is not None else {}
            )
            authenticator = self.authenticator(
                self, temp_auth_details, guest, **visitor_options
            )
            retained = False
            try:
                try:
                    authed = await authenticator.login(guest)
                except Exception:
                    if not ignore_auth_errors or not auth_json:
                        raise
                    authed = None
                if authed and authenticator.is_authed():
                    if not guest:
                        # Guest sessions have no account login issues to surface.
                        issues = await authed.get_login_issues()
                        authed.issues = issues if issues.get("data") else None
                    self.add_auth(authed)
                    retained = True
                elif ignore_auth_errors and auth_json:
                    authed = self._create_auth_ignoring_errors(
                        authenticator, temp_auth_details, auth_json,
                    )
                    retained = True
            finally:
                # Includes failed and cancelled initialization. Successful models
                # retain ownership through the registry until close_pools().
                if not retained:
                    await authenticator.close()
        return authed

    @asynccontextmanager
    async def login_context(
        self,
        auth_json: dict[str, Any] | None = None,
        curl_string: str | None = None,
        guest: bool = False,
        ignore_auth_errors: bool = False,
    ):
        from ultima_scraper_api.apis.onlyfans.authenticator import (
            extract_auth_details_from_curl,
        )

        if auth_json is None:
            auth_json = {}
        authed = None
        if auth_json:
            authed = self.find_auth(auth_json["id"])
        if not authed:
            temp_auth_details = self.create_auth_details(auth_json)
            authenticator = self.authenticator(self, temp_auth_details, guest)
            if curl_string:
                temp_auth_details = extract_auth_details_from_curl(curl_string)
                authenticator = self.authenticator(self, temp_auth_details)
            if ignore_auth_errors and auth_json:
                try:
                    temp_authed = await authenticator.login(guest)
                except Exception:
                    # ignore_auth_errors: a failed login falls through as unauthed.
                    logger.debug("Ignored login failure", exc_info=True)
                    temp_authed = None
                if temp_authed and temp_authed.is_authed():
                    authed = temp_authed
                    if not guest:
                        issues = await authed.get_login_issues()
                        authed.issues = issues if issues.get("data") else None
                    self.add_auth(authed)
                else:
                    authed = self._create_auth_ignoring_errors(
                        authenticator,
                        temp_auth_details,
                        auth_json,
                    )
                yield authed
                return
            async with authenticator as temp_authed:
                if temp_authed and temp_authed.is_authed():
                    authed = temp_authed
                    if not guest:
                        issues = await authed.get_login_issues()
                        authed.issues = issues if issues.get("data") else None
                    self.add_auth(authed)
                yield authed
        else:
            yield authed

    async def remove_invalid_auths(self):
        for auth in self.auths.copy().values():
            if not auth.is_authed():
                await self.remove_auth(auth)

    async def remove_auth(self, auth: "ultima_scraper_api.auth_types") -> None:
        await asyncio.gather(
            self.websocket_manager.close_connection(f"onlyfans_{auth.id}"),
            super().remove_auth(auth),
            return_exceptions=True,
        )

    def create_auth_details(self, auth_json: dict[str, Any] | None = None):
        """If you've got a auth.json file, you can load it into python and pass it through here.

        Args:
            auth_json (dict[str, Any], optional): [description]. Defaults to {}.

        Returns:
            auth_details: [auth_details object]
        """
        if auth_json is None:
            auth_json = {}
        return AuthDetails(**auth_json).upgrade_legacy(auth_json)

    def convert_api_type_to_key(
        self,
        value: StoryModel | PostModel | MessageModel | Any,
        make_plural: bool = True,
    ):
        if isinstance(value, StoryModel):
            final_value = ContentTypeTransformer("Story")
        elif isinstance(value, PostModel):
            final_value = ContentTypeTransformer("Post")
        elif isinstance(value, MessageModel):
            final_value = ContentTypeTransformer("Message")
        elif isinstance(value, MassMessageModel):
            final_value = ContentTypeTransformer("MassMessage")
        else:
            raise TypeError("api content type not found")
        if make_plural:
            final_value = final_value.plural()
        else:
            final_value = final_value.value
        return final_value

    class CategorizedContent:
        def __init__(self) -> None:
            self.MassMessages: dict[int, MassMessageModel] = {}
            self.Stories: dict[int, StoryModel] = {}
            self.Chats: dict[int, ChatModel] = {}
            self.Messages: dict[int, MessageModel] = {}
            self.Highlights: dict[int, HighlightModel] = {}
            self.Posts: dict[int, PostModel] = {}

        def __iter__(self) -> Iterator[tuple[str, Any]]:
            yield from self.__dict__.items()

        def get_keys(self):
            return [item[0] for item in self]

        def path_to_key(self, value: Path):
            for content_type, _ in self:
                for part in value.parts:
                    if content_type.lower() == part.lower():
                        return content_type

    # Use centralized MediaTypes from helpers
    from ultima_scraper_api.helpers import MediaTypes
