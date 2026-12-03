import json
import unittest
from pathlib import Path
from unittest.mock import mock_open, patch

import requests
from bs4 import BeautifulSoup

# common creates an S3 client at import time. Tests never need AWS credentials.
with patch("boto3.client"):
    import goodreads


fixtures = Path(__file__).parent / "fixtures"
read_widget = (fixtures / "goodreads-read.js").read_text()
reading_profile = (fixtures / "goodreads-currently-reading.html").read_text()
shelf_html = (fixtures / "goodreads-shelf.html").read_text()


class ParseGoodreadsTest(unittest.TestCase):
    def test_read_widget_preserves_full_title_and_cleans_review_url(self):
        self.assertEqual(
            goodreads.parse_read_widget(read_widget),
            [
                {
                    "title": "Those Who Leave and Those Who Stay (Neapolitan Novels, #3)",
                    "url": "https://www.goodreads.com/review/show/9075328959",
                    "author": "Elena Ferrante",
                    "finished": "",
                }
            ],
        )

    def test_currently_reading_profile(self):
        self.assertEqual(
            goodreads.parse_currently_reading_profile(reading_profile),
            [
                {
                    "title": "The Story of the Lost Child (Neapolitan Novels, #4)",
                    "url": "https://www.goodreads.com/book/show/25242224-the-story-of-the-lost-child",
                    "author": "Elena Ferrante",
                    "started": "",
                }
            ],
        )

    def test_widget_decodes_unicode_entities_and_escaped_apostrophes(self):
        widget = read_widget.replace("Elena Ferrante", r"Ren\u00e9 O\'Brien &amp; Co.")
        self.assertEqual(
            goodreads.parse_read_widget(widget)[0]["author"], "René O'Brien & Co."
        )

    def test_widget_javascript_is_not_executed(self):
        with self.assertRaises(ValueError):
            goodreads.parse_read_widget("var widget_code = document.cookie;")

    def test_broken_sources_are_not_empty_shelves(self):
        for parser in (
            goodreads.parse_read_widget,
            goodreads.parse_currently_reading_profile,
        ):
            for body in ("", "<html><title>Sign in</title></html>", "Bad link"):
                with self.subTest(parser=parser.__name__, body=body):
                    with self.assertRaises(ValueError):
                        parser(body)

    def test_read_widget_rejects_wrong_shelf(self):
        with self.assertRaises(ValueError):
            goodreads.parse_read_widget(
                read_widget.replace("shelf=read", "shelf=to-read")
            )

    def test_read_widget_rejects_wrong_account(self):
        with self.assertRaises(ValueError):
            goodreads.parse_read_widget(
                read_widget.replace("74431442-blair-nangle", "744314420-other-user")
            )

    def test_read_widget_rejects_empty_read_list(self):
        widget = "var widget_code = '<div class=\"gr_custom_container_\"></div>'"
        with self.assertRaises(ValueError):
            goodreads.parse_read_widget(widget)

    def test_currently_reading_allows_explicitly_empty_container(self):
        self.assertEqual(
            goodreads.parse_currently_reading_profile(
                '<div id="currentlyReadingReviews"></div>'
            ),
            [],
        )

    def test_changed_currently_reading_layout_is_not_an_empty_shelf(self):
        for content in ("Unexpected page", '<div class="changed"><img /></div>'):
            with self.subTest(content=content):
                with self.assertRaises(ValueError):
                    goodreads.parse_currently_reading_profile(
                        f'<div id="currentlyReadingReviews">{content}</div>'
                    )

    def test_incomplete_book_is_rejected(self):
        with self.assertRaises(ValueError):
            goodreads.parse_currently_reading_profile(
                reading_profile.replace('class="authorName"', 'class="changed"')
            )
        with self.assertRaises(ValueError):
            goodreads.parse_read_widget(read_widget.replace("Elena Ferrante", ""))

    def test_book_url_must_be_a_goodreads_book_or_review(self):
        with self.assertRaises(ValueError):
            goodreads.parse_currently_reading_profile(
                reading_profile.replace("/book/show/", "https://example.com/book/show/")
            )

    def test_limits_currently_reading_to_20(self):
        book = BeautifulSoup(reading_profile, "html.parser").select_one(".Updates")
        html = '<div id="currentlyReadingReviews">' + str(book) * 25 + "</div>"
        self.assertEqual(len(goodreads.parse_currently_reading_profile(html)), 20)

    def test_limits_read_widget_to_20(self):
        html = '<div class="gr_custom_container_"><h2 class="gr_custom_header_">'
        html += f'<a href="/review/list/{goodreads.goodreads_user_id}?shelf=read">Books</a></h2>'
        html += (
            '<div class="gr_custom_each_container_">'
            '<div class="gr_custom_book_container_"><a title="Book"></a></div>'
            '<div class="gr_custom_title_"><a href="/review/show/123">Book</a></div>'
            '<div class="gr_custom_author_"><a>Author</a></div></div>'
        ) * 25
        html += "</div>"
        # Use the same escaped string literal format as the real widget.
        widget = "var widget_code = '" + json.dumps(html)[1:-1] + "'"
        self.assertEqual(len(goodreads.parse_read_widget(widget)), 20)


class FetchGoodreadsTest(unittest.TestCase):
    @patch("goodreads.requests.get")
    def test_fetch_has_timeout_and_returns_body(self, get):
        get.return_value.status_code = 200
        get.return_value.url = "https://www.goodreads.com/user/show/74431442"
        get.return_value.text = reading_profile
        self.assertEqual(goodreads.fetch_url(get.return_value.url), reading_profile)
        get.return_value.raise_for_status.assert_called_once_with()
        self.assertLessEqual(get.call_args.kwargs["timeout"], 10)
        self.assertGreater(get.call_args.kwargs["timeout"], 0)

    @patch("goodreads.requests.get")
    def test_http_errors_propagate(self, get):
        for status in (404, 500):
            with self.subTest(status=status):
                get.return_value.raise_for_status.side_effect = requests.HTTPError(
                    str(status)
                )
                with self.assertRaises(requests.HTTPError):
                    goodreads.fetch_url("https://www.goodreads.com/user/show/74431442")

    @patch("goodreads.requests.get")
    def test_timeout_propagates(self, get):
        get.side_effect = requests.Timeout("Timed out")
        with self.assertRaises(requests.Timeout):
            goodreads.fetch_url("https://www.goodreads.com/user/show/74431442")

    @patch("goodreads.requests.get")
    def test_login_wall_is_rejected(self, get):
        get.return_value.status_code = 200
        for url, body in (
            ("https://www.goodreads.com/user/sign_in", "Login"),
            ("https://www.goodreads.com/user/show/74431442", "<title>Sign in</title>"),
        ):
            with self.subTest(url=url):
                get.return_value.url = url
                get.return_value.text = body
                with self.assertRaises(ValueError):
                    goodreads.fetch_url("https://www.goodreads.com/user/show/74431442")


class PublishGoodreadsTest(unittest.TestCase):
    def setUp(self):
        patch("goodreads.get_goodreads_cookie", return_value="").start()
        self.fetch = patch("goodreads.fetch_url").start()
        self.upload = patch("goodreads.upload_file", return_value=True).start()
        self.copy = patch("goodreads.copy_file").start()
        self.open = patch("builtins.open", mock_open()).start()
        self.addCleanup(patch.stopall)

    def test_success_publishes_both_shelves_after_fetching(self):
        self.fetch.side_effect = [read_widget, reading_profile]

        def check_all_sources_fetched(**kwargs):
            self.assertEqual(self.fetch.call_count, 2)
            return True

        self.upload.side_effect = check_all_sources_fetched
        goodreads.lambda_handler({}, None)
        self.assertEqual(self.upload.call_count, 2)
        self.assertEqual(self.copy.call_count, 2)
        self.assertEqual(
            [call.kwargs["object_name"] for call in self.upload.call_args_list],
            ["goodreads-read.json", "goodreads-currently-reading.json"],
        )
        body = "".join(call.args[0] for call in self.open().write.call_args_list)
        self.assertIn('"finished": ""', body)
        self.assertIn('"started": ""', body)

    def test_bad_second_source_does_not_publish_first_shelf(self):
        self.fetch.side_effect = [read_widget, "<html>Bad link</html>"]
        with self.assertRaises(ValueError):
            goodreads.lambda_handler({}, None)
        self.open.assert_not_called()
        self.upload.assert_not_called()
        self.copy.assert_not_called()

    def test_bad_first_source_does_not_publish(self):
        self.fetch.return_value = "<html>Bad link</html>"
        with self.assertRaises(ValueError):
            goodreads.lambda_handler({}, None)
        self.open.assert_not_called()
        self.upload.assert_not_called()
        self.copy.assert_not_called()

    def test_fetch_errors_do_not_publish(self):
        for error in (requests.HTTPError("404"), requests.Timeout("Timed out")):
            with self.subTest(error=error):
                self.fetch.side_effect = error
                with self.assertRaises(type(error)):
                    goodreads.lambda_handler({}, None)
                self.open.assert_not_called()
                self.upload.assert_not_called()
                self.copy.assert_not_called()

    def test_failed_upload_does_not_archive_old_data(self):
        self.fetch.side_effect = [read_widget, reading_profile]
        self.upload.return_value = False
        with self.assertRaises(RuntimeError):
            goodreads.lambda_handler({}, None)
        self.copy.assert_not_called()

    def test_archive_failure_is_reported(self):
        self.fetch.side_effect = [read_widget, reading_profile]
        self.copy.side_effect = RuntimeError("Archive failed")
        with self.assertRaises(RuntimeError):
            goodreads.lambda_handler({}, None)


class AuthenticatedGoodreadsTest(unittest.TestCase):
    def test_partial_dates_preserve_their_precision(self):
        for value, expected in (
            ("Sep 2026", "2026-09"),
            ("September 2026", "2026-09"),
            ("  Sep   2026  ", "2026-09"),
            ("2026", "2026"),
        ):
            with self.subTest(value=value):
                self.assertEqual(goodreads.parse_shelf_date(value), expected)

    def test_partial_dates_in_both_shelves(self):
        for shelf, original, field in (
            ("read", "Oct 14, 2026", "finished"),
            ("currently-reading", "Oct 01, 2026", "started"),
        ):
            for value, expected in (("Sep 2026", "2026-09"), ("2026", "2026")):
                with self.subTest(shelf=shelf, value=value):
                    books = goodreads.parse_shelf_html(
                        shelf_html.replace(original, value), shelf
                    )
                    self.assertEqual(books[0][field], expected)

    def test_invalid_partial_dates_are_rejected(self):
        for value in ("Unknown 2026", "Sep", "2026-99", "Sep 2026 extra"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    goodreads.parse_shelf_date(value)

    def test_shelf_dates_and_author(self):
        book = goodreads.parse_shelf_html(shelf_html, "read")[0]
        self.assertEqual(book["finished"], "2026-10-14")
        self.assertEqual(book["author"], "Elena Ferrante")
        self.assertEqual(
            book["url"], "https://www.goodreads.com/review/show/8947385400"
        )
        book = goodreads.parse_shelf_html(shelf_html, "currently-reading")[0]
        self.assertEqual(book["started"], "2026-10-01")

    def test_unknown_dates_are_empty_but_invalid_dates_are_rejected(self):
        self.assertEqual(goodreads.parse_shelf_date("not set"), "")
        self.assertEqual(goodreads.parse_shelf_date(" January 2, 2026 "), "2026-01-02")
        with self.assertRaises(ValueError):
            goodreads.parse_shelf_date("Feb 30, 2026")
        book = goodreads.parse_shelf_html(
            shelf_html.replace("Oct 14, 2026", "not set"), "read"
        )[0]
        self.assertEqual(book["finished"], "")

    def test_changed_layout_or_missing_dates_rejected(self):
        for html in (
            "<title>Sign in</title>",
            '<tbody id="booksBody"></tbody>',
            shelf_html.replace("field date_read", "field changed"),
        ):
            with self.subTest(html=html):
                with self.assertRaises(ValueError):
                    goodreads.parse_shelf_html(html, "read")

    def test_shelf_limit(self):
        page = BeautifulSoup(shelf_html, "html.parser")
        row = page.select_one("tr")
        html = '<tbody id="booksBody">' + str(row) * 25 + "</tbody>"
        self.assertEqual(len(goodreads.parse_shelf_html(html, "read")), 20)

    @patch("goodreads.boto3.client")
    def test_environment_override_avoids_aws(self, client):
        for cookie in ("session=example", ""):
            with patch.dict("os.environ", {"GOODREADS_COOKIE": cookie}):
                self.assertEqual(goodreads.get_goodreads_cookie(), cookie)
        client.assert_not_called()

    @patch.dict("os.environ", {}, clear=True)
    @patch("goodreads.boto3.client")
    def test_cookie_from_secrets_manager(self, client):
        client.return_value.get_secret_value.return_value = {
            "SecretString": '{"cookie":"session=example"}'
        }
        self.assertEqual(goodreads.get_goodreads_cookie(), "session=example")

    @patch.dict("os.environ", {}, clear=True)
    @patch("goodreads.boto3.client")
    def test_missing_secret_falls_back(self, client):
        from botocore.exceptions import ClientError

        client.return_value.get_secret_value.side_effect = ClientError(
            {"Error": {"Code": "ResourceNotFoundException"}}, "GetSecretValue"
        )
        self.assertEqual(goodreads.get_goodreads_cookie(), "")

    @patch("goodreads.get_goodreads_cookie", return_value="session=private")
    @patch("goodreads.fetch_url", side_effect=[shelf_html, shelf_html])
    def test_valid_cookie_uses_authenticated_shelves(self, fetch, cookie):
        books = goodreads.fetch_books()
        self.assertEqual(books["read"][0]["finished"], "2026-10-14")
        self.assertEqual(books["currently-reading"][0]["started"], "2026-10-01")
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(fetch.call_args.kwargs, {"cookie": "session=private"})

    @patch("goodreads.get_goodreads_cookie", return_value="session=private")
    @patch("goodreads.fetch_url")
    def test_expired_cookie_uses_public_sources_without_cookie(self, fetch, cookie):
        fetch.side_effect = [ValueError("Sign in"), read_widget, reading_profile]
        with self.assertLogs(level="WARNING") as logs:
            books = goodreads.fetch_books()
        self.assertEqual(books["read"][0]["finished"], "")
        self.assertNotIn("session=private", " ".join(logs.output))
        self.assertEqual(fetch.call_args_list[1].kwargs, {})
        self.assertEqual(fetch.call_args_list[2].kwargs, {})

    @patch("goodreads.get_goodreads_cookie", return_value="session=private")
    @patch("goodreads.fetch_url")
    @patch("goodreads.upload_file")
    def test_both_sources_fail_without_upload(self, upload, fetch, cookie):
        fetch.side_effect = [requests.Timeout(), requests.HTTPError()]
        with self.assertRaises(requests.HTTPError):
            goodreads.lambda_handler({}, None)
        upload.assert_not_called()

    @patch("goodreads.get_goodreads_cookie", return_value="session=private")
    @patch("goodreads.fetch_url")
    def test_second_authenticated_shelf_failure_discards_first(self, fetch, cookie):
        fetch.side_effect = [
            shelf_html,
            ValueError("Bad layout"),
            read_widget,
            reading_profile,
        ]
        self.assertEqual(goodreads.fetch_books()["read"][0]["finished"], "")

    @patch("goodreads.requests.get")
    def test_authenticated_requests_never_follow_redirects(self, get):
        get.return_value.status_code = 302
        get.return_value.headers = {"Location": "https://example.com/sign_in"}
        with self.assertRaises(ValueError):
            goodreads.fetch_url(
                "https://www.goodreads.com/review/list/74431442", cookie="private"
            )
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        self.assertEqual(get.call_args.kwargs["headers"]["Cookie"], "private")
        get.assert_called_once()

    @patch("goodreads.requests.get")
    def test_same_host_canonical_redirect_allowed(self, get):
        from unittest.mock import Mock

        get.side_effect = [
            Mock(
                status_code=302,
                headers={"Location": "/user/show/74431442-blair-nangle"},
            ),
            Mock(status_code=200, url=goodreads.profile_url, text=reading_profile),
        ]
        self.assertEqual(goodreads.fetch_url(goodreads.profile_url), reading_profile)
        self.assertEqual(get.call_count, 2)

    @patch("goodreads.requests.get")
    def test_signin_redirect_rejected_without_forwarding_cookie(self, get):
        get.return_value.status_code = 302
        get.return_value.headers = {"Location": "/user/sign_in"}
        with self.assertRaises(ValueError):
            goodreads.fetch_url(goodreads.profile_url, cookie="private")
        get.assert_called_once()


if __name__ == "__main__":
    unittest.main()
