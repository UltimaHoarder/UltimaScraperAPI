import asyncio
import copy
import functools
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, cast

import orjson
import requests
from aiofiles import os as async_os
from alive_progress import alive_bar  # type: ignore
from bs4 import BeautifulSoup
from dateutil.relativedelta import relativedelta
from mergedeep import Strategy, merge  # type: ignore

import ultima_scraper_api
from ultima_scraper_api.classes.prepare_webhooks import Discord, Embed

if TYPE_CHECKING:
    api_types = ultima_scraper_api.api_types
    auth_types = ultima_scraper_api.auth_types


os_name = platform.system()


def clean_text(string: str, remove_spaces: bool = False):
    html_parser = "lxml" if importlib.util.find_spec("lxml") else "html.parser"
    matches = ["\n", "<br>"]
    for m in matches:
        string = string.replace(m, " ").strip()
    string = " ".join(string.split())
    string = BeautifulSoup(string, html_parser).get_text()
    SAFE_PTN = r"[|\^&+\-%*/=!:\"?><]"
    string = re.sub(SAFE_PTN, " ", string.strip()).strip()
    if remove_spaces:
        string = string.replace(" ", "_")
    return string


async def format_media_set(media_set: list[dict[str, Any]]):
    merged = cast(dict[str, Any], merge({}, *media_set, strategy=Strategy.ADDITIVE))
    if "directories" in merged:
        for directory in merged["directories"]:
            await async_os.makedirs(directory, exist_ok=True)
        merged.pop("directories")
    return merged


def prompt_modified(message: str, path: Path | None = None):
    input(message)
    return
    # Need to move this to an edit config function (tired of all the pop ups)
    editor = shutil.which(
        os.environ.get("EDITOR", "notepad" if os_name == "Windows" else "nano")
    )
    if editor:
        print(message)
        subprocess.run([editor, path], check=True)
    else:
        input(message)


def import_json(json_path: Path):
    with json_path.open(encoding="utf-8") as o_file:
        json_file = orjson.loads(o_file.read())
        return json_file


def export_json(data: list[Any] | dict[str, Any], filepath: Path):
    if filepath.suffix:
        filepath.parent.mkdir(exist_ok=True)
    filepath.write_bytes(orjson.dumps(data, option=orjson.OPT_INDENT_2))


def object_to_json(item: Any):
    _json = orjson.loads(item.json())
    return _json


def get_config[T](config_path: Path, config_class: type[T]) -> tuple[T, bool]:
    json_config = import_json(config_path)
    if "supported" in json_config:
        config_path.rename(config_path.parent.joinpath("old_config.json"))
    old_json_config = copy.deepcopy(json_config)
    new_json_config = old_json_config
    converted_object = config_class(**new_json_config)
    new_json_config = object_to_json(converted_object)
    updated = bool(json_config)
    status = "updated" if updated else "created"
    if new_json_config != old_json_config:
        export_json(new_json_config, config_path)
        prompt_modified(
            f"The {config_path} file has been {status}. Fill in whatever you need to fill in and then press enter when done.\n",
        )

    return converted_object, updated


def open_partial(path: Path) -> BinaryIO:
    prefix, extension = os.path.splitext(path)
    while True:
        partial_path = f"{prefix}{extension}.part"
        return open(partial_path, "wb")


async def send_webhook(
    item: "auth_types",
    webhook_hide_sensitive_info: bool,
    webhook_links: list[str],
    category: str,
    category2: str,
):
    if category == "auth_webhook":
        for webhook_link in webhook_links:
            auth = item
            username = auth.username
            if webhook_hide_sensitive_info:
                username = "REDACTED"
            message = Discord()
            embed = Embed()
            embed.title = f"Auth {category2.capitalize()}"
            embed.add_field("username", username)
            message.embeds.append(embed)
            message = orjson.loads(json.dumps(message, default=lambda o: o.__dict__))
            await asyncio.to_thread(requests.post, webhook_link, json=message)
    if category == "download_webhook":
        subscriptions = await item.get_subscriptions()
        for subscription in subscriptions:
            if await subscription.user.if_scraped():
                for webhook_link in webhook_links:
                    message = Discord()
                    embed = Embed()
                    embed.title = f"Downloaded: {subscription.username}"
                    embed.add_field("username", subscription.username)
                    # Not every site's user model has a post count.
                    post_count = getattr(subscription.user, "posts_count", 0)
                    embed.add_field("post_count", str(post_count))
                    embed.add_field("link", subscription.user.get_link())
                    # Fansly gives the avatar as a media object, not a URL.
                    avatar = subscription.user.avatar
                    embed.image.url = avatar if isinstance(avatar, str) else ""
                    message.embeds.append(embed)
                    message = orjson.loads(
                        json.dumps(message, default=lambda o: o.__dict__)
                    )
                    await asyncio.to_thread(requests.post, webhook_link, json=message)


def find_between(s: str, start: str, end: str):
    format = f"{start}(.+?){end}"
    x = re.search(format, s)
    if x:
        x = x.group(1)
    else:
        x = s
    return x


def extract_string_between_characters(text: str, opening_char: str, closing_char: str):
    pattern = re.escape(opening_char) + r"(.*?)" + re.escape(closing_char)
    matches = re.findall(pattern, text)
    return matches


def module_chooser(domain: str, json_sites: dict[str, Any]):
    string = "Select Site: "
    separator = " | "
    site_names: list[str] = []
    wl = ["onlyfans", "fansly"]
    bl = []
    site_count = len(json_sites)
    count = 0
    for x in json_sites:
        if not wl:
            if x in bl:
                continue
        elif x not in wl:
            continue
        string += str(count) + " = " + x
        site_names.append(x)
        if count + 1 != site_count:
            string += separator

        count += 1
    if domain and domain not in site_names:
        string = f"{domain} not supported"
        site_names = []
    return string, site_names


async def replace_path(old_string: str, new_string: str, path: Path):
    return Path(path.as_posix().replace(old_string, new_string))


def get_current_month_dates():
    current_date = datetime.now().astimezone()
    first_day = current_date.replace(day=1)
    last_day = first_day + relativedelta(months=1, days=-1)
    return first_day, last_day


def get_date_range_past_days(days: int = 31):
    current_date = datetime.now().astimezone()
    first_day = current_date - timedelta(days=days)
    return first_day, current_date


def date_between_custom_range(
    date_value: datetime, start_date: datetime, end_date: datetime
):
    return start_date < date_value < end_date


def date_between_cur_month(date_value: datetime):
    current_date = datetime.now().astimezone()
    first_day = current_date.replace(day=1)
    last_day = first_day + relativedelta(months=1, days=-1)
    return first_day.date() < date_value.date() < last_day.date()


def split_string(identifiers: str):
    result = re.split(r"[,\n]", identifiers)

    split_identifiers = [s.strip() for s in result]
    return split_identifiers


def is_pascal_case(s: str):
    # Check if the string is not empty and starts with an uppercase letter
    if s and s[0].isupper():
        # Check if the string contains only letters and digits
        return all(c.isupper() or c.islower() or c.isdigit() for c in s)
    return False


class ProgressBar:
    def __init__(self, title: str = ""):
        self.title = title

    async def gather(self, tasks: list[asyncio.Task[Any]]):
        def increment(method: Any, _task: Any):
            method()

        with alive_bar(len(tasks)) as bar:  # type:ignore
            bar.title(self.title)  # type:ignore
            for task in tasks:
                task.add_done_callback(functools.partial(increment, bar))
            await asyncio.gather(*tasks)
        return [task.result() for task in tasks]
