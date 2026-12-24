"""Regressions for the private timeline's CloudKit author mapping and rendering."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from build_timeline import load_page_copy, page_html, render_comment, render_entry, render_reactions
from sync_timeline import interactions, projected, resolve_authors


def participant(record_id, *, email=None, status="ACCEPTED"):
    return {
        "acceptanceStatus": status,
        "userIdentity": {
            "userRecordName": record_id,
            "nameComponents": {"givenName": "Same display name"},
            "lookupInfo": {"emailAddress": email} if email else {"phoneNumber": "000"},
        },
    }


def record(kind, author, text):
    fields = {"associatedAssetRef": {"value": {"recordName": "photo"}}}
    if kind == "CPLTextComment":
        fields["commentText"] = {"value": text}
    else:
        fields["emojiStringEnc"] = {"value": text}
    return projected({
        "recordType": kind,
        "recordName": f"{kind}-{author}",
        "created": {"userRecordName": author},
        "fields": fields,
    })


class TimelineTest(unittest.TestCase):
    def setUp(self):
        self.account = {"dsInfo": {"appleId": "me@example.test"}}
        self.share = {"participants": [
            participant("my-icloud-id", email="ME@example.test"),
            participant("partner-private-id"),
            participant("pending-invite", status="INVITED"),
        ]}
        self.authors = resolve_authors(self.account, self.share)

    def test_partner_comment_renders_distinct_sticker_by_cloudkit_id(self):
        my_comment = record("CPLTextComment", "my-icloud-id", "我的留言")
        partner_comment = record("CPLTextComment", "partner-private-id", "<她的留言>")
        comments = interactions({r["recordName"]: r for r in (my_comment, partner_comment)}, self.authors)["asset"]["photo"]
        self.assertEqual([comment["author_style"] for comment in comments], ["self", "partner"])
        entry = {"asset_id": "photo", "date": None, "comments": comments, "reactions": []}
        with patch("build_timeline.web_media", return_value=("photo.jpg", "motion.mp4", "motion.mov")):
            html = render_entry(entry, None)
        self.assertIn('class="comment comment--partner"', html)
        self.assertIn('class="comment comment--self"', html)
        self.assertIn("&lt;她的留言&gt;", html)
        self.assertNotIn("照片旁的话", html)
        self.assertRegex(html, r'<button [^>]*class="live-trigger"[^>]*>LIVE</button>')

    def test_own_comment_omits_the_display_timestamp(self):
        comment = {"author": "Example", "text": "A memory", "date": "2025-04-08T19:30:00+00:00"}
        own = render_comment({**comment, "author_style": "self"})
        partner = render_comment({**comment, "author_style": "partner"})
        self.assertIn("A memory", own)
        self.assertNotIn("<time", own)
        self.assertIn('<time datetime="2025-04-08T19:30:00+00:00">04.08</time>', partner)

    def test_partner_reaction_uses_partner_sticker(self):
        reaction = record("CPLReact", "partner-private-id", "👍")
        reactions = interactions({reaction["recordName"]: reaction}, self.authors)["asset"]["photo"]
        self.assertIn('class="reaction reaction--partner"', render_reactions(reactions))
        self.assertIn("👍", render_reactions(reactions))

    def test_pending_unknown_and_ambiguous_members_are_not_partner(self):
        self.assertEqual(self.authors["pending-invite"]["style"], "unknown")
        outsider = record("CPLTextComment", "unknown-id", "未知作者")
        items = interactions({outsider["recordName"]: outsider}, self.authors)["asset"]["photo"]
        self.assertEqual(items[0]["author_style"], "unknown")
        self.share["participants"].append(participant("another-accepted-id"))
        authors = resolve_authors(self.account, self.share)
        self.assertEqual(authors["partner-private-id"]["style"], "unknown")
        self.assertEqual(authors["another-accepted-id"]["style"], "unknown")
        unidentified_account = resolve_authors({"dsInfo": {}}, self.share)
        self.assertNotIn("partner", {x["style"] for x in unidentified_account.values()})

    def test_navigation_puts_world_between_memories_and_list(self):
        html = page_html("Example", "world", "", copy=load_page_copy())
        self.assertLess(html.index('data-nav="memories"'), html.index('data-nav="world"'))
        self.assertLess(html.index('data-nav="world"'), html.index('data-nav="list"'))
        self.assertIn('data-nav="world" aria-current="page"', html)


    def test_build_rereads_page_copy_in_same_process(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "scripts" / "data").mkdir(parents=True)
            (root / "scripts" / "site.html").write_text("<p>{{subtitle}}</p>", encoding="utf-8")
            copy_path = root / "scripts" / "data" / "page-copy.json"
            copy = load_page_copy()
            with patch("build_timeline.ROOT", root):
                for subtitle in ("Previous caption", "Fresh <caption>"):
                    copy["world"]["subtitle"] = subtitle
                    copy_path.write_text(json.dumps(copy), encoding="utf-8")
                    rendered = page_html("Example", "world", "", copy=load_page_copy())
                    expected = subtitle.replace("<", "&lt;").replace(">", "&gt;")
                    self.assertEqual(rendered, f"<p>{expected}</p>")
