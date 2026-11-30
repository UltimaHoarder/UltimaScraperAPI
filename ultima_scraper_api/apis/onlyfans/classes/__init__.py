# type:ignore
from ultima_scraper_api.apis.onlyfans.classes import (
    auth_model,
    extras,
    mass_message_model,
    media_model,
    message_model,
    only_drm,
    post_model,
    story_model,
    subscription_count_model,
    subscription_model,
    user_model,
)

content_types = (
    story_model.StoryModel
    | post_model.PostModel
    | message_model.MessageModel
    | mass_message_model.MassMessageModel
)

__all__ = [
    "auth_model",
    "content_types",
    "extras",
    "mass_message_model",
    "media_model",
    "message_model",
    "only_drm",
    "post_model",
    "story_model",
    "subscription_count_model",
    "subscription_model",
    "user_model",
]
