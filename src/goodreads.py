import json
import logging
import os
import re
import time
from datetime import datetime
from urllib.parse import parse_qs, urljoin, urlparse

import requests
import boto3
from botocore.exceptions import BotoCoreError, ClientError
from botocore.config import Config
from bs4 import BeautifulSoup

from common import configure_logging, upload_file, copy_file

configure_logging()

goodreads_user_id: str = "74431442"
read_widget_url: str = (
    f"https://www.goodreads.com/review/custom_widget/{goodreads_user_id}"
    "?shelf=read&num_books=20&order=d&sort=date_read"
)
profile_url: str = f"https://www.goodreads.com/user/show/{goodreads_user_id}"


def fetch_url(url: str, cookie: str = "") -> str:
    headers = {"User-Agent": "Mozilla/5.0"}
    if cookie:
        headers["Cookie"] = cookie
    # Follow canonical-URL redirects manually so a raw Cookie header can never
    # leak to another host (including an Amazon sign-in page).
    deadline = time.monotonic() + 10
    for _ in range(3):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise requests.Timeout("Goodreads request timed out")
        response = requests.get(
            url, headers=headers, timeout=min(10, remaining), allow_redirects=False
        )
        response.raise_for_status()
        if not 300 <= response.status_code < 400:
            break
        location = response.headers.get("Location")
        if not location:
            raise ValueError("Goodreads redirect is missing its location")
        target = urljoin(url, location)
        parsed_target = urlparse(target)
        if (
            parsed_target.scheme != "https"
            or parsed_target.netloc != "www.goodreads.com"
            or "/user/sign_in" in parsed_target.path
        ):
            raise ValueError("Goodreads redirected outside its public/shelf pages")
        url = target
    else:
        raise ValueError("Goodreads returned too many redirects")
    page = BeautifulSoup(response.text, "html.parser")
    if "/user/sign_in" in urlparse(response.url).path or (
        page.title and page.title.get_text(strip=True).lower() == "sign in"
    ):
        raise ValueError("Goodreads returned a sign-in page")
    return response.text


def get_goodreads_cookie() -> str:
    # An explicitly empty override forces the public flow, without AWS access.
    if "GOODREADS_COOKIE" in os.environ:
        return os.environ["GOODREADS_COOKIE"].strip()
    try:
        client = boto3.client(
            "secretsmanager",
            region_name="eu-west-2",
            config=Config(
                connect_timeout=2, read_timeout=3, retries={"max_attempts": 0}
            ),
        )
        secret = client.get_secret_value(SecretId="diet-goodreads-cookie")[
            "SecretString"
        ]
        payload = json.loads(secret)
        if not isinstance(payload, dict) or not isinstance(payload.get("cookie"), str):
            raise ValueError("Invalid Goodreads cookie secret format")
        return payload["cookie"].strip()
    except (BotoCoreError, ClientError, KeyError, ValueError):
        logging.warning("Goodreads cookie unavailable; using public sources")
        return ""


def parse_shelf_date(value: str) -> str:
    value = " ".join(value.split())
    if value.lower() in ("", "not set", "not set.", "—", "--"):
        return ""
    # Preserve Goodreads' date precision rather than inventing a day/month.
    for date_format, output_format in (
        ("%b %d, %Y", "%Y-%m-%d"),
        ("%B %d, %Y", "%Y-%m-%d"),
        ("%Y-%m-%d", "%Y-%m-%d"),
        ("%b %Y", "%Y-%m"),
        ("%B %Y", "%Y-%m"),
        ("%Y", "%Y"),
    ):
        try:
            return datetime.strptime(value, date_format).strftime(output_format)
        except ValueError:
            pass
    raise ValueError("Goodreads returned an unrecognised shelf date")


def parse_shelf_html(html: str, shelf_name: str) -> list[dict]:
    page = BeautifulSoup(html, "html.parser")
    container = page.select_one("#booksBody")
    if container is None:
        raise ValueError("Goodreads shelf is missing its book table")
    rows = container.select("tr.bookalike")
    if not rows:
        # A missing/changed row selector must not masquerade as an empty shelf.
        raise ValueError("Goodreads shelf unexpectedly contains no book rows")
    date_field = "finished" if shelf_name == "read" else "started"
    date_column = "date_read" if shelf_name == "read" else "date_started"
    books = []
    for row in rows[:20]:
        title = row.select_one("td.title .value a")
        author = row.select_one("td.author .value a")
        link = row.select_one('td.actions a[href*="/review/show/"]')
        date = row.select_one(f"td.{date_column} .value")
        if title is None or author is None or link is None or date is None:
            raise ValueError("Goodreads shelf is missing book fields")
        author_name = author.get_text(strip=True)
        if ", " in author_name:
            last, first = author_name.split(", ", 1)
            author_name = f"{first} {last}"
        book = parse_book(
            title.get("title") or title.get_text(" ", strip=True),
            author_name,
            link.get("href", ""),
            date_field,
        )
        date_value = date.select_one(f".{date_column}_value")
        book[date_field] = parse_shelf_date(
            (date_value if date_value is not None else date).get_text(" ", strip=True)
        )
        books.append(book)
    return books


def fetch_books() -> dict[str, list[dict]]:
    cookie = get_goodreads_cookie()
    if cookie:
        try:
            books = {}
            for shelf in ("read", "currently-reading"):
                sort = "date_read" if shelf == "read" else "date_started"
                url = (
                    f"https://www.goodreads.com/review/list/{goodreads_user_id}"
                    f"?shelf={shelf}&sort={sort}&order=d&per_page=20"
                )
                books[shelf] = parse_shelf_html(fetch_url(url, cookie=cookie), shelf)
        except (requests.RequestException, ValueError):
            # Never log exception bodies, headers, or cookies.
            logging.warning(
                "Authenticated Goodreads scrape failed; cookie may have expired. "
                "Falling back to public sources (dates unavailable; currently-reading is a preview)"
            )
        else:
            logging.info("Goodreads source: authenticated shelves")
            return books

    logging.info("Goodreads source: public widget/profile (dates unavailable)")
    return {
        "read": parse_read_widget(fetch_url(read_widget_url)),
        "currently-reading": parse_currently_reading_profile(fetch_url(profile_url)),
    }


def clean_url(url: str) -> str:
    return url.split("?")[0] if url else ""


def parse_book(title: str, author: str, link: str, date_field: str) -> dict:
    url = clean_url(urljoin("https://www.goodreads.com", link))
    parsed_url = urlparse(url)
    if (
        not title.strip()
        or not author.strip()
        or parsed_url.scheme != "https"
        or parsed_url.netloc != "www.goodreads.com"
        or not re.match(r"^/(?:review|book)/show/\d+", parsed_url.path)
    ):
        raise ValueError("Goodreads returned an incomplete or invalid book")
    # The public widget and profile do not expose reading dates.
    return {
        "title": title.strip(),
        "url": url,
        "author": author.strip(),
        date_field: "",
    }


def parse_read_widget(js_body: str) -> list[dict]:
    match = re.search(r"\bvar\s+widget_code\s*=\s*'((?:\\.|[^'\\])*)'", js_body, re.S)
    if not match:
        raise ValueError("Goodreads read widget is missing its HTML payload")
    # Decode the string literal without evaluating any JavaScript. JSON supports
    # the widget's escapes except escaped single quotes, which need no escaping.
    escaped_html = re.sub(
        r"\\.", lambda m: "'" if m.group() == r"\'" else m.group(), match.group(1)
    )
    html = json.loads('"' + escaped_html + '"')
    page = BeautifulSoup(html, "html.parser")
    container = page.select_one(".gr_custom_container_")
    header = container.select_one(".gr_custom_header_ a") if container else None
    header_url = urlparse(header.get("href", "")) if header else None
    if (
        not header_url
        or not re.fullmatch(
            rf"/review/list/{goodreads_user_id}(?:-[^/]+)?", header_url.path
        )
        or parse_qs(header_url.query).get("shelf") != ["read"]
    ):
        raise ValueError("Goodreads read widget is missing its expected shelf")
    entries = container.select(".gr_custom_each_container_")
    if not entries:
        raise ValueError("Goodreads read widget unexpectedly contains no books")

    books = []
    for entry in entries[:20]:
        book_link = entry.select_one(".gr_custom_book_container_ a")
        title_link = entry.select_one(".gr_custom_title_ a")
        author_link = entry.select_one(".gr_custom_author_ a")
        if not book_link or not title_link or not author_link:
            raise ValueError("Goodreads read widget is missing book fields")
        books.append(
            parse_book(
                book_link.get("title") or title_link.get_text(strip=True),
                author_link.get_text(strip=True),
                title_link.get("href", ""),
                "finished",
            )
        )
    return books


def parse_currently_reading_profile(html: str) -> list[dict]:
    page = BeautifulSoup(html, "html.parser")
    container = page.select_one("#currentlyReadingReviews")
    if container is None:
        raise ValueError("Goodreads profile is missing its currently-reading section")
    entries = container.select(".Updates")
    if not entries and (container.get_text(strip=True) or container.find()):
        raise ValueError("Goodreads currently-reading section has an unexpected layout")

    books = []
    for entry in entries[:20]:
        title_link = entry.select_one(".bookTitle")
        author_link = entry.select_one(".authorName")
        if not title_link or not author_link:
            raise ValueError("Goodreads profile is missing book fields")
        books.append(
            parse_book(
                title_link.get_text(strip=True),
                author_link.get_text(strip=True),
                title_link.get("href", ""),
                "started",
            )
        )
    return books


def process_shelf(shelf_name: str, processed_books: list[dict]) -> None:
    bucket = "diet.blairnangle.com"
    latest_file_name = f"goodreads-{shelf_name}.json"

    logging.info(f"Writing {latest_file_name} to temporary directory")

    with open(f"/tmp/{latest_file_name}", "w") as f:
        json.dump(processed_books, f)

    new_file_name = f"goodreads-{shelf_name}-{time.strftime('%Y-%m-%d')}.json"

    logging.info(
        f"Uploading {len(processed_books)} books in {latest_file_name} to {bucket}"
    )

    if not upload_file(
        file_name=f"/tmp/{latest_file_name}",
        bucket=bucket,
        object_name=latest_file_name,
    ):
        raise RuntimeError(f"Failed to upload {latest_file_name}")

    logging.info(f"Archiving data to {new_file_name}")

    copy_file(
        existing_file=latest_file_name,
        new_file=new_file_name,
        bucket=bucket,
    )
    logging.info(f"Successfully archived data to {new_file_name}")


def lambda_handler(event, context):
    logging.info(
        f"Beginning execution of goodreads.py with Lambda event: {str(event)} and Lambda context: {str(context)}"
    )

    # Validate both sources before writing either shelf. A broken source must
    # never replace the last successful output with an empty list.
    books = fetch_books()
    for shelf, shelf_books in books.items():
        process_shelf(shelf, shelf_books)
