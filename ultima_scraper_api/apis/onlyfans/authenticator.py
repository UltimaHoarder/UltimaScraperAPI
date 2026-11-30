import asyncio
import hashlib
import random
import re
import string
import time
from typing import Any
from urllib.parse import urlparse

import python_socks
from aiohttp_socks import ProxyInfo

from ultima_scraper_api.apis import api_helper
from ultima_scraper_api.apis.onlyfans.classes.auth_model import OnlyFansAuthModel
from ultima_scraper_api.apis.onlyfans.classes.extras import (
    AuthDetails,
    ErrorDetails,
    create_headers,
)
from ultima_scraper_api.apis.onlyfans.onlyfans import OnlyFansAPI
from ultima_scraper_api.apis.onlyfans.urls import APIRoutes
from ultima_scraper_api.managers.session_manager import AuthedSession


def extract_auth_details_from_curl(credentials: str) -> AuthDetails:
    # Support Windows-style curl which escapes quotes with ^ and may include ^ characters
    windows_curl = credentials.replace("^", "")

    # Try -H "cookie: ..." first, fallback to -b "..." formats for cookies (both *nix and windows-style)
    cookie_match = re.search(r'-H\s*"cookie:\s*([^\"]+)"', windows_curl, re.IGNORECASE)
    if not cookie_match:
        cookie_match = re.search(r"-H\s*'cookie:\s*([^']+)'", windows_curl, re.IGNORECASE)
    if not cookie_match:
        cookie_match = re.search(r'-b\s*"([^\"]+)"', windows_curl, re.IGNORECASE)
    if not cookie_match:
        cookie_match = re.search(r"-b\s*'([^']+)'", windows_curl, re.IGNORECASE)

    # x-bc and user-agent may appear as headers with -H
    xbc_match = re.search(r'-H\s*"x-bc:\s*([^\"]+)"', windows_curl, re.IGNORECASE)
    if not xbc_match:
        xbc_match = re.search(r"-H\s*'x-bc:\s*([^']+)'", windows_curl, re.IGNORECASE)
    # Also accept header formats without surrounding quotes
    if not xbc_match:
        xbc_match = re.search(r"-H\s*x-bc:\s*([^\s]+)", windows_curl, re.IGNORECASE)

    ua_match = re.search(r'-H\s*"user-agent:\s*([^\"]+)"', windows_curl, re.IGNORECASE)
    if not ua_match:
        ua_match = re.search(r"-H\s*'user-agent:\s*([^']+)'", windows_curl, re.IGNORECASE)
    if not ua_match:
        ua_match = re.search(r"-H\s*user-agent:\s*([^\s]+)", windows_curl, re.IGNORECASE)

    if not (cookie_match and xbc_match and ua_match):
        raise ValueError(
            "Could not parse cookie, x-bc, or user-agent from curl command"
        )

    return AuthDetails(
        cookie=cookie_match.group(1),
        x_bc=xbc_match.group(1),
        user_agent=ua_match.group(1),
    )


class OnlyFansAuthenticator:
    def __init__(
        self,
        api: "OnlyFansAPI",
        auth_details: AuthDetails | None = None,
        guest: bool = False,
        *,
        guest_session_key: str | None = None,
    ) -> None:
        self.api = api
        # A fresh AuthDetails per authenticator: the auth model mutates it.
        self.auth_details = auth_details if auth_details is not None else AuthDetails()
        # The auth model updates auth_details.id from /me (usually 0 for a
        # guest). Preserve the caller's ownership key before that update.
        self.guest_registration_id = self.auth_details.id if guest else None
        # A pooled visitor is a guest before its bounded client is constructed.
        self.guest = guest if guest_session_key is not None else False
        proxy_info = None
        if self.auth_details.proxy_url:
            try:
                proxy_info = ProxyInfo(
                    *python_socks.parse_proxy_url(self.auth_details.proxy_url)
                )
            except ValueError:
                # An unparsable proxy URL means a direct connection.
                pass
        self.auth_session = AuthedSession(
            self, api.session_manager, proxy=proxy_info,
            guest_session_key=guest_session_key,
        )
        self.auth_attempt = 0
        self.max_attempts = 10
        self.errors: list[ErrorDetails] = []
        self.active = False
        self.guest = guest
        self.__raw__: dict[str, Any] | None = None

    async def __aenter__(self):
        return await self.login(self.guest)

    async def __aexit__(self, *args: object) -> None:
        await self.close()

    async def close(self):
        await self.auth_session.active_session.close()

    def create_auth(self):
        auth = OnlyFansAuthModel(self)
        # Connect to Redis if enabled (fire and forget, don't wait)

        try:
            from ultima_scraper_api.managers.redis import get_redis

            redis_manager = get_redis()
            if redis_manager and not redis_manager.is_connected:
                asyncio.create_task(redis_manager.connect())
        except RuntimeError:
            pass  # No running event loop; Redis connects on first use instead
        return auth

    def create_user(self, auth: OnlyFansAuthModel):
        assert self.__raw__ is not None
        return auth.resolve_user(self.__raw__)

    async def login(self, guest: bool = False) -> OnlyFansAuthModel | None:
        """Authenticate with OnlyFans API, optionally as guest."""
        self.auth_session.session_manager.start_rate_limit_checker()

        # Setup authentication headers
        url = APIRoutes().me()
        auth_id = str(self.auth_details.cookie.auth_id)
        self.auth_session.headers = create_headers(
            self.api.dynamic_rules,
            auth_id,
            self.auth_details.x_bc,
            self.auth_details.user_agent,
            url,
        )

        # Determine if we should use guest mode
        has_auth_id = bool(auth_id)
        should_fallback_to_guest = has_auth_id and guest

        if guest and not should_fallback_to_guest:
            return await self._login_as_guest(url)

        self.guest = False

        # Attempt authentication with retry logic
        while self.auth_attempt < self.max_attempts:
            await self.process_auth()
            self.auth_attempt += 1

            # Handle 2FA if needed
            await self._handle_2fa()

            # Check for terminal errors
            if not self.is_authed() and self.errors:
                error_message = self.errors[-1].message
                if any(
                    term in error_message
                    for term in ("token", "Code wrong", "Please refresh")
                ):
                    break
                continue

            if self.is_authed():
                return self.create_auth()

        # Fallback to guest mode if authentication failed
        if should_fallback_to_guest:
            return await self._login_as_guest(url)

        return None

    async def _login_as_guest(self, link: str) -> OnlyFansAuthModel:
        """Login as a guest user without authentication."""
        self.guest = True
        self.__raw__ = await self.auth_session.json_request(link)
        self.auth_details.activate_guest()
        return self.create_auth()

    async def _handle_2fa(self) -> None:
        """Handle 2FA authentication if required."""
        if not self.errors:
            return

        error = self.errors[-1]
        if error.code != 101:
            return

        if not self.auth_details.support_2fa:
            return

        url = APIRoutes().two_factor_challenge()
        max_attempts = 3

        for attempt in range(1, max_attempts + 1):
            print(f"2FA Attempt {attempt}/{max_attempts}")
            code = input("Enter 2FA Code\n")

            data: dict[str, Any] = {
                "code": code,
                "rememberMe": True,
            }

            response = await self.auth_session.json_request(
                url, method="POST", payload=data
            )

            if isinstance(response, ErrorDetails):
                error.message = response.message
            else:
                print("Success")
                self.active = False
                self.errors.remove(error)
                await self.process_auth()
                break

    async def process_auth(self) -> "OnlyFansAuthenticator":
        if not self.maxed_out_auth_attempts():
            url = APIRoutes().me()
            json_resp = await self.auth_session.json_request(url)
            await self.resolve_auth_errors(json_resp)
            self.__raw__ = json_resp
            if not self.errors and json_resp["isAuth"]:
                self.auth_details.active = True
                self.auth_details.email = json_resp.get("email", "")
            else:
                assert self.auth_details.id
                url = APIRoutes().users(self.auth_details.id)
                json_resp = await self.auth_session.json_request(url)
                await self.resolve_auth_errors(json_resp)
                self.auth_details.active = False
        return self

    def maxed_out_auth_attempts(self):
        return self.auth_attempt >= self.max_attempts

    def is_authed(self):
        return self.auth_details.active

    async def resolve_auth_errors(self, response: ErrorDetails | dict[str, Any]):
        # Adds an error object to self.auth.errors
        if isinstance(response, ErrorDetails):
            error = response
        elif "error" in response:
            error = response["error"]
            error = ErrorDetails(error)
        else:
            self.errors.clear()
            return
        error_message = error.message
        error_code = error.code
        if error_code == 0:
            pass
        elif error_code == 101:
            error_message = "Blocked by 2FA."
        elif error_code == 401:
            # Session/Refresh
            error_message = "Invalid Auth Info"
        error.code = error_code
        error.message = error_message
        match error_code:
            case 0:
                pass
            case _:
                await api_helper.handle_error_details(error)
        self.errors.append(error)

    def create_request_headers(
        self,
        link: str,
        custom_cookies: str = "",
        extra_headers: dict[str, str] | None = None,
    ):
        session_manager = self.auth_session.session_manager
        dynamic_rules = self.api.dynamic_rules
        headers = self.auth_session.headers.copy()
        if "https://onlyfans.com/api2/v2/" in link:
            headers["app-token"] = dynamic_rules.app_token
            headers["cookie"] = self.auth_details.cookie.convert()

            if self.guest:
                headers["x-bc"] = "".join(
                    random.choice(string.digits + string.ascii_lowercase)
                    for _ in range(40)
                )
            headers |= self.create_signed_headers(link)
            session_manager.time2sleep = 5
        elif ".mpd" in link:
            headers["cookie"] = custom_cookies
        else:
            headers["cookie"] = self.auth_details.cookie.convert() + custom_cookies
        if extra_headers:
            headers.update(extra_headers)
        return headers

    def create_signed_headers(
        self, link: str, auth_id: int = 0, time_: int | None = None
    ):
        # Users: 300000 | Creators: 301000
        headers: dict[str, Any] = {}
        final_time = str(round(time.time())) if not time_ else str(time_)
        path = urlparse(link).path
        query = urlparse(link).query
        if query:
            auth_id = self.auth_details.id if self.auth_details.id else auth_id
            headers["user-id"] = str(auth_id)
        path = path if not query else f"{path}?{query}"
        dynamic_rules = self.api.dynamic_rules
        a = [dynamic_rules.static_param, final_time, path, str(auth_id)]
        msg = "\n".join(a)
        message = msg.encode("utf-8")
        hash_object = hashlib.sha1(message)
        sha_1_sign = hash_object.hexdigest()
        sha_1_b = sha_1_sign.encode("ascii")
        checksum = (
            sum([sha_1_b[number] for number in dynamic_rules.checksum_indexes])
            + dynamic_rules.checksum_constant
        )
        headers["sign"] = dynamic_rules.format.format(sha_1_sign, abs(checksum))
        headers["time"] = final_time
        return headers
