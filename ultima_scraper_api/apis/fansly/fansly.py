from collections.abc import Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from ultima_scraper_api.apis.api_streamliner import StreamlinedAPI
from ultima_scraper_api.apis.fansly.classes.extras import AuthDetails
from ultima_scraper_api.apis.fansly.classes.message_model import MessageModel
from ultima_scraper_api.apis.fansly.classes.post_model import PostModel
from ultima_scraper_api.apis.fansly.classes.story_model import StoryModel
from ultima_scraper_api.apis.fansly.urls import APIRoutes
from ultima_scraper_api.config import UltimaScraperAPIConfig
from ultima_scraper_api.managers.websocket_manager import WebSocketManager

if TYPE_CHECKING:
    from ultima_scraper_api.apis.fansly.classes.auth_model import FanslyAuthModel


class FanslyAPI(StreamlinedAPI):
    def __init__(
        self,
        config: UltimaScraperAPIConfig | None = None,
        websocket_manager: WebSocketManager | None = None,
    ) -> None:
        if config is None:
            config = UltimaScraperAPIConfig()
        self.site_name: Literal["Fansly"] = "Fansly"
        StreamlinedAPI.__init__(self, self, config)
        self.auths: dict[int, FanslyAuthModel] = {}
        self.api_routes = APIRoutes()

        # Store WebSocket manager (passed from UltimaScraperAPI)
        self.websocket_manager = (
            websocket_manager if websocket_manager else WebSocketManager(config=config)
        )
        # TODO: Implement FanslyWebSocket class
        self.websocket_impl_class = None  # FanslyWebSocket when implemented

        from ultima_scraper_api.apis.fansly.authenticator import FanslyAuthenticator

        self.authenticator = FanslyAuthenticator

    def find_auth(self, identifier: int):
        return self.auths.get(identifier)

    def find_user(self, identifier: int | str):
        return [
            user
            for auth in self.auths.values()
            for user in (
                auth.users.values()
                if isinstance(identifier, str)
                else [auth.users.get(identifier)]
            )
            if user
            and (
                user.username.lower() == identifier.lower()
                if isinstance(identifier, str)
                else True
            )
        ]

    async def login(self, auth_json: dict[str, Any] | None = None, guest: bool = False):
        # An import signs in before it knows the account, so has no id yet.
        if auth_json is None:
            auth_json = {}
        authed = self.find_auth(auth_json["id"]) if auth_json.get("id") else None
        if not authed:
            temp_auth_details = self.create_auth_details(auth_json)
            authenticator = self.authenticator(self, temp_auth_details)
            authed = await authenticator.login(guest)
            if authed and authenticator.is_authed():
                self.add_auth(authed)
                # Don't close authenticator - auth model reuses its session!
            else:
                # Only close on failure (auth model wasn't created)
                await authenticator.close()
        return authed

    @asynccontextmanager
    async def login_context(self, auth_json: dict[str, Any] | None = None, guest: bool = False):
        # An import signs in before it knows the account, so has no id yet.
        if auth_json is None:
            auth_json = {}
        authed = self.find_auth(auth_json["id"]) if auth_json.get("id") else None
        if not authed:
            temp_auth_details = self.create_auth_details(auth_json)
            authenticator = self.authenticator(self, temp_auth_details, guest)
            async with authenticator as temp_authed:
                if temp_authed and temp_authed.is_authed():
                    authed = temp_authed
                    self.add_auth(authed)
                yield authed
        else:
            yield authed

    async def remove_invalid_auths(self):
        for auth in self.auths.copy().values():
            if not auth.is_authed():
                await self.remove_auth(auth)

    def create_auth_details(self, auth_json: dict[str, Any] | None = None) -> AuthDetails:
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
            final_value = self.ContentTypeTransformer("Story")
        elif isinstance(value, PostModel):
            final_value = self.ContentTypeTransformer("Post")
        elif isinstance(value, MessageModel):
            final_value = self.ContentTypeTransformer("Message")
        else:
            raise TypeError("api content type not found")
        if make_plural:
            final_value = final_value.plural()
        else:
            final_value = final_value.value
        return final_value

    class ContentTypeTransformer:
        def __init__(self, value: str) -> None:
            self.value = value

        def plural(self):
            match self.value.capitalize():
                case "Story":
                    final_value = "Stories"
                case "Post":
                    final_value = "Posts"
                case "Message":
                    final_value = "Messages"
                case _:
                    raise ValueError("key not found")
            if self.value[0].isupper():
                final_value = final_value.capitalize()
            return final_value

        def singular(self):
            match self.value.capitalize():
                case "Stories":
                    final_value = "Story"
                case "Posts":
                    final_value = "Post"
                case "Messages":
                    final_value = "Message"
                case _:
                    raise ValueError("key not found")
            if self.value[0].isupper():
                final_value = final_value.capitalize()
            return final_value

    class CategorizedContent:
        def __init__(self) -> None:
            self.Stories: dict[int, StoryModel] = {}
            self.Chats: dict[int, Any] = {}
            self.Messages: dict[int, MessageModel] = {}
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
