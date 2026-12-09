from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from html.parser import HTMLParser
from unicodedata import normalize
from urllib.parse import urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree

from translation import description_language

import requests

GOOGLE = "https://www.googleapis.com/books/v1/volumes"
OPEN_LIBRARY = "https://openlibrary.org"
SHELF = "https://shlf.bid"
DNB = "https://services.dnb.de/sru/dnb"
MARC_NS = {"marc": "http://www.loc.gov/MARC21/slim"}


class DescriptionParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in {"p", "br", "li", "div"}:
            self.parts.append("\n")


def description_text(value):
    parser = DescriptionParser()
    parser.feed((value or "")[:12000])
    return "".join(parser.parts).strip()


def metadata(book_id, title, authors=None, description="", pages=None, genre="",
             cover="", isbn="", language=""):
    return dict(book_id=book_id, title=title, authors=", ".join(authors or []),
                description=description, pages=pages, genre=genre, cover=cover,
                isbn=isbn, language=language)


def fetch(url, **params):
    response = requests.get(url, params=params, timeout=7,
                            headers={"User-Agent": "ReadingJournal/1.0"})
    response.raise_for_status()
    return response.json()


def google_fetch(url, **params):
    if key := os.getenv("GOOGLE_BOOKS_API_KEY"):
        params["key"] = key
    return fetch(url, **params)


def google_book(item):
    info = item["volumeInfo"]
    cover = urlsplit(info.get("imageLinks", {}).get("thumbnail", ""))
    cover_url = urlunsplit(cover._replace(scheme="https")) if cover.netloc else ""
    isbn = next((entry["identifier"] for entry in info.get("industryIdentifiers", [])
                 if entry["type"] == "ISBN_13"), "")
    return metadata("google:" + item["id"], info["title"], info.get("authors"),
                    description_text(info.get("description")), info.get("pageCount"),
                    ", ".join(info.get("categories", [])), cover_url, isbn,
                    info.get("language", ""))


def open_book(item):
    cover_id = item.get("covers", [None])
    cover_id = cover_id[0] if cover_id else None
    cover = f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg" if cover_id and cover_id > 0 else ""
    return metadata("open:" + item["key"].split("/")[-1], item["title"],
                    item.get("author_name"), pages=item.get("number_of_pages"),
                    cover=cover, isbn=next(iter(item.get("isbn_13", [])), ""),
                    language=", ".join(item.get("language", [])))


def google_search(query, isbn):
    results = google_fetch(GOOGLE, q=f"isbn:{isbn}" if isbn else query,
                           maxResults=12, printType="books")
    return [google_book(item) for item in results.get("items", [])]


def open_search(query, isbn):
    if isbn:
        edition = fetch(f"{OPEN_LIBRARY}/isbn/{isbn}.json")
        return [open_book(edition)]

    results = fetch(OPEN_LIBRARY + "/search.json", q=query, limit=12,
                    fields="key,title,author_name,edition_key,cover_i,editions,editions.key,editions.title,editions.cover_i,editions.language")
    books = []
    for work in results.get("docs", []):
        editions = work.get("editions", {}).get("docs", [])
        if editions:
            edition = editions[0]
            edition["covers"] = [edition.get("cover_i")]
        elif work.get("edition_key"):
            edition = dict(key=work["edition_key"][0], title=work["title"],
                           covers=[work.get("cover_i")])
        else:
            continue
        edition["author_name"] = work.get("author_name", [])
        books.append(open_book(edition))
    return books


def shelf_book(item, isbn=""):
    cover = urljoin(SHELF, item.get("cover") or "")
    description = item.get("description") or {}
    return metadata("shelf:" + str(item["id"]), item["title"],
                    [author["name"] for author in item.get("authors", [])],
                    description_text(description.get("text")),
                    genre=", ".join(tag["label"] for tag in item.get("tags", [])),
                    cover=cover if item.get("cover") else "", isbn=isbn,
                    language=item.get("language", ""))


def shelf_search(query, isbn):
    if isbn:
        result = fetch(f"{SHELF}/api/v1/isbn/{isbn}")
        return [shelf_book(result["book"], isbn)]
    result = fetch(SHELF + "/api/v1/search", q=query, limit=12)
    return [shelf_book(item) for item in result.get("results", [])]


def dnb_book(record):
    def fields(tag, code):
        path = f"marc:datafield[@tag='{tag}']/marc:subfield[@code='{code}']"
        return [(field.text or "").replace("\x98", "").replace("\x9c", "").strip()
                for field in record.findall(path, MARC_NS) if field.text]

    leader = record.findtext("marc:leader", "", MARC_NS)
    if len(leader) < 8 or leader[6:8] != "am":
        return None
    record_id = record.findtext("marc:controlfield[@tag='001']", "", MARC_NS)
    titles = fields("245", "a")
    if not record_id or not titles:
        return None

    names = fields("100", "a")
    for field in record.findall("marc:datafield[@tag='700']", MARC_NS):
        if field.findtext("marc:subfield[@code='4']", "", MARC_NS) == "aut":
            if name := field.findtext("marc:subfield[@code='a']", "", MARC_NS):
                names.append(name)
    authors = []
    for name in names:
        last, separator, first = name.partition(",")
        authors.append(f"{first.strip()} {last.strip()}" if separator and first else name)
    isbn = next((value for item in fields("020", "a") if (value := canonical_isbn(item))), "")
    if not authors and not isbn:
        return None

    extent = " ".join(fields("300", "a"))
    page_match = re.search(r"\b([1-9][0-9]{0,5})\s+(?:Seiten?|pages?|S\.)", extent, re.I)
    genres = list(dict.fromkeys(fields("655", "a")))
    return metadata("dnb:" + record_id, titles[0].rstrip(" /:"), authors,
                    description_text("\n\n".join(fields("520", "a"))),
                    int(page_match[1]) if page_match else None,
                    ", ".join(genres), isbn=isbn, language=", ".join(fields("041", "a")))


def dnb_search(query, isbn):
    # Only tokenizer output is interpolated into the CQL literal.
    words = re.findall(r"[^\W_]+", query, flags=re.UNICODE)
    if not isbn and not words:
        return []
    term = f'num = "{isbn}"' if isbn else f'woe all "{" ".join(words)}"'
    response = requests.get(DNB, params={
        "version": "1.1", "operation": "searchRetrieve", "recordSchema": "MARC21-xml",
        "query": term, "maximumRecords": 30,
    }, timeout=7, headers={"User-Agent": "KaliLog/1.1"})
    response.raise_for_status()
    try:
        data = ElementTree.fromstring(response.content)
    except ElementTree.ParseError as error:
        raise requests.RequestException("Ungültige Katalogantwort der DNB") from error
    if data.find(".//{*}diagnostic") is not None:
        raise requests.RequestException("Die DNB konnte die Suchanfrage nicht verarbeiten.")
    books = [book for record in data.findall(".//marc:record", MARC_NS) if (book := dnb_book(record))]
    if isbn:
        return [book for book in books if canonical_isbn(book["isbn"]) == isbn]

    query_words = {normalized(word) for word in words}
    return sorted(books, key=lambda book: (
        -len(query_words & {normalized(word) for word in re.findall(r"[^\W_]+",
                                           book["title"] + " " + book["authors"])}),
        -quality(book),
    ))[:12]


def normalized(value):
    return "".join(char for char in normalize("NFKD", value.casefold()) if char.isalnum())


def canonical_isbn(value):
    value = re.sub(r"[ -]", "", (value or "").upper())
    if re.fullmatch(r"[0-9]{10}|[0-9]{9}X", value):
        stem = "978" + value[:9]
        return stem + str(-sum(int(digit) * (1 if i % 2 == 0 else 3)
                               for i, digit in enumerate(stem)) % 10)
    return value if re.fullmatch(r"[0-9]{13}", value) else ""


def same_book(first, second):
    if first.get("book_id") and first["book_id"] == second.get("book_id"):
        return True
    isbn = canonical_isbn(first.get("isbn"))
    if isbn and isbn == canonical_isbn(second.get("isbn")):
        return True
    authors = normalized(first.get("authors") or "")
    return bool(authors and authors == normalized(second.get("authors") or "")
                and normalized(first["title"]) == normalized(second["title"]))


def quality(book):
    return sum(bool(book[field]) for field in ("description", "pages", "genre", "cover", "authors"))


def merge_books(candidates):
    base = max(candidates, key=quality).copy()
    ordered = sorted(candidates, key=quality, reverse=True)
    descriptions = [item["description"] for item in ordered if item["description"]]
    if descriptions:
        base["description"] = next((value for value in descriptions if description_language(value) == "de"),
                                   descriptions[0])
    for field in ("cover", "genre", "authors"):
        if not base[field]:
            base[field] = next((item[field] for item in ordered if item[field]), "")
    exact = [item for item in ordered if item["book_id"] == base["book_id"] or
             base["isbn"] and canonical_isbn(base["isbn"]) == canonical_isbn(item["isbn"])]
    if not base["pages"]:
        base["pages"] = next((item["pages"] for item in exact if item["pages"]), None)
    if not base["isbn"]:
        base["isbn"] = next((item["isbn"] for item in exact if item["isbn"]), "")
    return base


def search_books(query):
    isbn = canonical_isbn(query)
    failures = []
    groups = []
    with ThreadPoolExecutor(max_workers=4) as executor:
        jobs = [executor.submit(provider, query, isbn) for provider in
                (google_search, open_search, shelf_search, dnb_search)]
        for job in jobs:
            try:
                results = job.result()
            except requests.HTTPError as error:
                if error.response.status_code != 404:
                    failures.append(error)
                continue
            except requests.RequestException as error:
                failures.append(error)
                continue
            for book in results:
                matches = [group for group in groups if any(same_book(book, item) for item in group)]
                if matches:
                    combined = [item for group in matches for item in group]
                    groups = [group for group in groups if group not in matches]
                    groups.append(combined + [book])
                else:
                    groups.append([book])
    if not groups and len(failures) == len(jobs):
        raise failures[0]
    results = []
    for group in groups:
        book = merge_books(group)
        book["candidates"] = group
        results.append(book)
    query_tokens = {normalized(word) for word in re.findall(r"[^\W_]+", query)}
    def relevance(book):
        text = f'{book["title"]} {book["authors"]}'
        tokens = {normalized(word) for word in re.findall(r"[^\W_]+", text)}
        return -len(query_tokens & tokens), -quality(book)

    results.sort(key=relevance)
    return results[:18]


def enrich_book(candidates):
    known = list(candidates)
    unique = {item["book_id"]: item for item in candidates}
    selected = sorted(unique.values(), key=quality, reverse=True)
    # Fetch at most one detail record per catalog, and only for the selected book.
    ids = {}
    for item in selected:
        provider = item["book_id"].split(":")[0]
        if provider != "dnb":
            ids.setdefault(provider, item["book_id"])
    with ThreadPoolExecutor(max_workers=3) as executor:
        for future in [executor.submit(get_book, item) for item in ids.values()]:
            try:
                known.append(future.result())
            except (requests.RequestException, ValueError):
                continue
    merged = merge_books(known)
    if not merged["cover"] and (isbn := canonical_isbn(merged["isbn"])):
        merged["cover"] = f"https://covers.openlibrary.org/b/isbn/{isbn}-L.jpg?default=false"
    merged.update(supplement_book(merged))
    return merged


def supplement_book(book):
    entries = json.loads(Path(__file__).with_name("catalog_supplements.json").read_text(encoding="utf-8"))
    for entry in entries:
        isbn = canonical_isbn(book.get("isbn"))
        same_isbn = isbn and isbn == entry["isbn"]
        same_title_author = (
            normalized(book.get("authors") or "") == normalized(entry["authors"])
            and normalized(book["title"]) in {normalized(title) for title in [entry["title"], *entry["aliases"]]}
        )
        if not (same_isbn or same_title_author):
            continue
        additions = {}
        if not book.get("description"):
            additions["description"] = entry["description"]
        # The verified cover belongs to the print ISBN. Older entries without
        # an ISBN can also match by the exact title and author.
        cover = book.get("cover") or ""
        if (same_isbn or not isbn) and (
            not cover or cover == f"https://covers.openlibrary.org/b/isbn/{entry['isbn']}-L.jpg?default=false"
        ):
            additions["cover"] = entry["cover"]
        return additions
    return {}


def journal_id(book):
    identity = normalized(book["title"]) + "\0" + normalized(book["authors"])
    if not book["authors"]:
        identity = canonical_isbn(book["isbn"]) or book["book_id"]
    return "catalog:" + sha256(identity.encode()).hexdigest()


def get_book(book_id):
    if re.fullmatch(r"google:[\w-]{1,100}", book_id, re.ASCII):
        return google_book(google_fetch(GOOGLE + "/" + book_id.split(":")[1]))
    if re.fullmatch(r"open:OL\d+M", book_id):
        edition = fetch(OPEN_LIBRARY + "/books/" + book_id.split(":")[1] + ".json")
        book = open_book(edition)
        book["language"] = ", ".join(item["key"].split("/")[-1] for item in edition.get("languages", []))
        work = {}
        if edition.get("works"):
            work_key = edition["works"][0]["key"]
            if re.fullmatch(r"/works/OL[0-9]+W", work_key):
                try:
                    work = fetch(OPEN_LIBRARY + work_key + ".json")
                except requests.RequestException:
                    pass
        if not book["cover"]:
            work_covers = [cover for cover in work.get("covers", []) if isinstance(cover, int) and cover > 0]
            if work_covers:
                book["cover"] = f"https://covers.openlibrary.org/b/id/{work_covers[0]}-L.jpg"
        description = edition.get("description") or work.get("description") or ""
        if isinstance(description, dict):
            description = description.get("value", "")
        book["description"] = description_text(description)
        book["genre"] = ", ".join((edition.get("genres") or work.get("subjects") or [])[:5])
        author_keys = [item["key"] for item in edition.get("authors", [])]
        if not author_keys:
            author_keys = [item["author"]["key"] for item in work.get("authors", [])]
        names = []
        for key in author_keys:
            if re.fullmatch(r"/authors/OL[0-9]+A", key):
                try:
                    if name := fetch(OPEN_LIBRARY + key + ".json").get("name"):
                        names.append(name)
                except requests.RequestException:
                    continue
        book["authors"] = ", ".join(names)
        return book
    if re.fullmatch(r"shelf:[0-9]{1,14}", book_id):
        return shelf_book(fetch(SHELF + "/api/v1/works/" + book_id.split(":")[1]))
    raise ValueError("Ungültige Buch-ID")

