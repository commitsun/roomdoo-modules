from datetime import datetime
from unittest.mock import patch

import feedparser

from odoo.addons.base.tests.common import BaseCommon

PARSE = feedparser.parse


def rss(*items):
    entries = "".join(
        "<item>"
        + "".join(f"<{tag}>{value}</{tag}>" for tag, value in item.items())
        + "</item>"
        for item in items
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
        f"<title>News</title>{entries}</channel></rss>"
    )


FIRST = {
    "guid": "https://example.org/first",
    "title": "First news",
    "link": "https://example.org/first",
    "description": "The first one",
    "pubDate": "Tue, 02 Jun 2026 10:00:00 +0000",
    "author": "news@example.org (Editor)",
}
SECOND = {
    "guid": "https://example.org/second",
    "title": "Second news",
    "link": "https://example.org/second",
    "description": "The second one",
    "pubDate": "Wed, 03 Jun 2026 10:00:00 +0000",
}


class TestRssSource(BaseCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.source = cls.env["rss.source"].create(
            {"title": "News", "source_url": "https://example.org/news.xml"}
        )
        cls.Post = cls.env["rss.post"]

    def _import(self, sources, feeds):
        """Import ``sources`` reading each feed from ``feeds`` by its URL."""
        with patch.object(feedparser, "parse", lambda url: PARSE(feeds[url])):
            sources.import_rss_feed()

    def test_import_creates_a_post_per_entry(self):
        enclosure = '<enclosure url="https://example.org/first.png" type="image/png"/>'
        feed = rss(FIRST, SECOND).replace("<author>", enclosure + "<author>")
        self._import(self.source, {self.source.source_url: feed})
        first = self.Post.search([("post_id", "=", "https://example.org/first")])
        self.assertRecordValues(
            first,
            [
                {
                    "title": "First news",
                    "link": "https://example.org/first",
                    "description": "The first one",
                    "publish_date": datetime(2026, 6, 2, 10, 0),
                    "author": "news@example.org (Editor)",
                    "image_url": "https://example.org/first.png",
                }
            ],
        )
        self.assertEqual(self.Post.search_count([]), 2)

    def test_an_entry_that_changed_updates_its_post(self):
        self._import(self.source, {self.source.source_url: rss(FIRST)})
        changed = dict(FIRST, title="First news, corrected")
        self._import(self.source, {self.source.source_url: rss(changed)})
        post = self.Post.search([])
        self.assertEqual(len(post), 1)
        self.assertEqual(post.title, "First news, corrected")

    def test_an_entry_that_did_not_change_leaves_its_post_alone(self):
        self._import(self.source, {self.source.source_url: rss(FIRST)})
        post = self.Post.search([])
        post.title = "Edited by hand"
        self._import(self.source, {self.source.source_url: rss(FIRST)})
        self.assertEqual(post.title, "Edited by hand")

    def test_the_cron_imports_every_source(self):
        other = self.env["rss.source"].create(
            {"title": "Other", "source_url": "https://example.org/other.xml"}
        )
        feeds = {self.source.source_url: rss(FIRST), other.source_url: rss(SECOND)}
        cron = self.env.ref("feed_rss.ir_cron_import_rss_feed")
        with patch.object(feedparser, "parse", lambda url: PARSE(feeds[url])):
            cron.ir_actions_server_id.run()
        self.assertEqual(
            sorted(self.Post.search([]).mapped("title")), ["First news", "Second news"]
        )

    def test_a_source_imports_only_its_own_feed(self):
        other = self.env["rss.source"].create(
            {"title": "Other", "source_url": "https://example.org/other.xml"}
        )
        feeds = {self.source.source_url: rss(FIRST), other.source_url: rss(SECOND)}
        self._import(self.source, feeds)
        self.assertEqual(self.Post.search([]).mapped("title"), ["First news"])

    def test_posts_are_listed_under_their_source(self):
        self._import(self.source, {self.source.source_url: rss(FIRST, SECOND)})
        domain = self.source.open_rss_posts()["domain"]
        self.assertEqual(self.Post.search_count(domain), 2)

    def test_a_post_imported_without_its_source_gets_it(self):
        self._import(self.source, {self.source.source_url: rss(FIRST)})
        post = self.Post.search([])
        post.rss_source_id = False
        self._import(self.source, {self.source.source_url: rss(FIRST)})
        self.assertEqual(self.Post.search([]), post)
        self.assertEqual(post.rss_source_id, self.source)

    def test_the_chatter_logs_each_new_or_changed_post(self):
        def bodies():
            return self.source.message_ids.mapped("body")

        self._import(self.source, {self.source.source_url: rss(FIRST, SECOND)})
        self.assertEqual(len(bodies()), 2)
        self.assertTrue(
            all("RSS feed imported successfully" in body for body in bodies())
        )
        self._import(self.source, {self.source.source_url: rss(FIRST, SECOND)})
        self.assertEqual(len(bodies()), 2)
        changed = dict(SECOND, description="The second one, corrected")
        self._import(self.source, {self.source.source_url: rss(FIRST, changed)})
        self.assertEqual(len(bodies()), 3)
        self.assertIn("Second news", bodies()[0])

    def test_an_entry_without_date_does_not_stop_the_import(self):
        undated = {key: value for key, value in FIRST.items() if key != "pubDate"}
        self._import(self.source, {self.source.source_url: rss(undated, SECOND)})
        posts = self.Post.search([], order="title")
        self.assertEqual(posts.mapped("title"), ["First news", "Second news"])
        self.assertFalse(posts[0].publish_date)
