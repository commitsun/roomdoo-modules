from .base import LegacyBaseModel


class FeedPost(LegacyBaseModel):
    postId: str
    title: str
    link: str
    description: str
    publishDate: str
    author: str
    imageUrl: str
