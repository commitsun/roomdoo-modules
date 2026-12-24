# Copyright 2023
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import hashlib
from datetime import datetime

import feedparser

from odoo import fields, models


class RssSource(models.Model):
    _name = "rss.source"
    _description = "Rss source"
    _inherit = ["mail.thread", "mail.activity.mixin"]

    title = fields.Char(
        help="Source title",
        required=True,
        translate=True,
    )
    source_url = fields.Char(
        help="Url of the RSS feed",
        required=True,
    )
    rss_post_ids = fields.One2many(
        comodel_name="rss.post",
        inverse_name="rss_source_id",
        string="Posts",
        help="Posts",
    )

    def import_rss_feed(self):
        """Import the posts of these sources or, when called on none, as the
        daily cron does, those of every source."""
        for source in self or self.search([]):
            source._import_rss_feed()

    def _import_rss_feed(self):
        self.ensure_one()
        feed = feedparser.parse(self.source_url)
        for entry in feed.entries:
            published_date = None
            if entry.get("published_parsed"):
                published_date = datetime(*entry.published_parsed[:6])
            post_content = (
                f"{entry.get('title', '')}"
                f"{entry.get('link', '')}"
                f"{entry.get('summary', '')}"
            )
            content_hash = hashlib.md5(post_content.encode("utf-8")).hexdigest()
            rss_post_vals = {
                "post_id": entry.get("id", entry.get("link", None)),
                "title": entry.get("title", None),
                "link": entry.get("link", None),
                "description": entry.get("summary", None),
                "publish_date": published_date,
                "author": entry.get("author", None),
                "image_url": next(
                    (
                        link.href
                        for link in entry.get("links", [])
                        if link.get("rel") == "enclosure"
                    ),
                    None,
                ),
                "hash_md5": content_hash,
                "rss_source_id": self.id,
            }
            try:
                rss_post = self.env["rss.post"].search(
                    [("post_id", "=", rss_post_vals["post_id"])]
                )
                if rss_post and (
                    rss_post.hash_md5 != rss_post_vals["hash_md5"]
                    or rss_post.rss_source_id != self
                ):
                    rss_post.write(rss_post_vals)
                elif not rss_post:
                    self.env["rss.post"].create(rss_post_vals)
                else:
                    continue
                self.message_post(
                    body=self.env._(
                        "RSS feed imported successfully %s", rss_post_vals["title"]
                    )
                )
            except Exception as e:
                self.message_post(
                    body=self.env._("Error importing RSS feed %(title)s: %(error)s")
                    % {
                        "title": rss_post_vals["title"],
                        "error": e,
                    }
                )

    def open_rss_posts(self):
        self.ensure_one()

        result = {
            "name": self.title,
            "view_mode": "list,form",
            "res_model": "rss.post",
            "type": "ir.actions.act_window",
            "domain": [("rss_source_id", "=", self.id)],
        }
        return result
