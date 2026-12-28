from odoo import api, models

from odoo.addons.pms_fastapi.dependencies import AuthenticatedEnv

from ..pms_api_rest_utils import pms_api_check_access
from ..router import legacy_route
from ..schemas.feed_post import FeedPost

SERVICE = "pms.feed.rss.service"


@legacy_route("GET", ["/feed-posts/"], response_model=list[FeedPost])
async def get_feed_posts(env: AuthenticatedEnv):
    return env[SERVICE].get_feed_posts()


class PmsFeedRss(models.AbstractModel):
    _name = "pms.feed.rss.service"
    _description = "Legacy PMS API service: feed-posts"

    @api.private
    def get_feed_posts(self):
        result_rss = []
        PmsFeedRss = FeedPost
        posts = (
            self.env["rss.post"].sudo().search([], limit=5, order="publish_date desc")
        )
        pms_api_check_access(user=self.env.user, records=posts)
        for post in posts:
            result_rss.append(
                PmsFeedRss(
                    postId=post.post_id,
                    title=post.title,
                    link=post.link,
                    description=post.description,
                    publishDate=str(post.publish_date),
                    author=post.author if post.author else "",
                    imageUrl=post.image_url or "",
                )
            )
        return result_rss
