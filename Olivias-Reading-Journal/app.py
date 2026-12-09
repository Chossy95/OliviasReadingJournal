import os
import random
import re
import secrets
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import click
import requests
from dotenv import load_dotenv
from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from flask_sqlalchemy import SQLAlchemy
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy.exc import IntegrityError

from catalog import canonical_isbn, enrich_book, journal_id, same_book, search_books, supplement_book
from translation import description_language, german_translation

load_dotenv()
app = Flask(__name__, instance_relative_config=True)
database_uri = os.getenv("DATABASE_URL") or "sqlite:///rosenlog.sqlite3"
database_uri = re.sub(r"^postgres(?:ql)?://", "postgresql+psycopg://", database_uri)
https = os.getenv("ROSENLOG_HTTPS") == "1"
secret = os.getenv("ROSENLOG_SECRET")
if https and (not secret or len(secret) < 32 or database_uri.startswith("sqlite")):
    raise RuntimeError("Für das Hosting sind ROSENLOG_SECRET und DATABASE_URL erforderlich.")
app.config.update(
    SECRET_KEY=secret or secrets.token_hex(32),
    SESSION_COOKIE_NAME="rosenlog_session",
    SQLALCHEMY_DATABASE_URI=database_uri,
    SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
    SESSION_COOKIE_SECURE=https,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    MAX_CONTENT_LENGTH=64_000,
)
Path(app.instance_path).mkdir(exist_ok=True)
db = SQLAlchemy(app)
STATUSES = ("Ungelesen", "Lese ich", "Gelesen", "Merkliste")
BERLIN = ZoneInfo("Europe/Berlin")


class Book(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    book_id = db.Column(db.String(120), unique=True, nullable=False)
    title = db.Column(db.Text, nullable=False)
    authors = db.Column(db.Text, default="")
    description = db.Column(db.Text, default="")
    pages = db.Column(db.Integer)
    genre = db.Column(db.Text, default="")
    cover = db.Column(db.Text, default="")
    isbn = db.Column(db.String(20), default="")
    language = db.Column(db.Text, default="")
    status = db.Column(db.String(20), nullable=False, default="Ungelesen")
    current_page = db.Column(db.Integer, nullable=False, default=0)
    finished_on = db.Column(db.Date, index=True)
    rating = db.Column(db.Integer)
    tags = db.Column(db.Text, default="")
    notes = db.Column(db.Text, default="")
    favorite = db.relationship("Favorite", uselist=False, lazy="selectin",
                               cascade="all, delete-orphan")

    @property
    def percent(self):
        return min(100, round(self.current_page * 100 / self.pages)) if self.pages else None


class Favorite(db.Model):
    book_id = db.Column(db.Integer, db.ForeignKey("book.id"), primary_key=True)


class ShareLink(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(64), nullable=False)


def today():
    return datetime.now(BERLIN).date()


@app.before_request
def validate_csrf():
    if request.method == "POST":
        submitted = request.form.get("csrf", "").encode()
        expected = session.get("csrf", "").encode()
        if not expected or not secrets.compare_digest(expected, submitted):
            abort(400)


@app.after_request
def private_response(response):
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
    return response


@app.context_processor
def csrf_context():
    return {"csrf": lambda: session.setdefault("csrf", secrets.token_hex(32)),
            "german_description": lambda text: text if description_language(text or "") in {"de", ""} else ""}


@app.cli.command("init-db")
def init_db_command():
    db.create_all()
    click.echo("Datenbank eingerichtet.")


def year_data():
    current = today().year
    completed = db.session.execute(db.select(Book.finished_on).where(
        Book.status == "Gelesen", Book.finished_on.is_not(None))).scalars()
    years = sorted({current, *(value.year for value in completed)}, reverse=True)
    year = request.args.get("jahr", type=int)
    if year not in years:
        year = current
    books = db.session.execute(db.select(Book).where(
        Book.status == "Gelesen", Book.finished_on >= date(year, 1, 1),
        Book.finished_on <= date(year, 12, 31)
    ).order_by(Book.finished_on.desc(), Book.id.desc())).scalars().all()
    return year, years, books


@app.get("/")
def home():
    books = db.session.execute(db.select(Book).order_by(Book.id.desc())).scalars().all()
    reading = [book for book in books if book.status == "Lese ich"]
    shelf_filter = request.args.get("status", "")
    if shelf_filter not in (*STATUSES, "Lieblingsbücher"):
        shelf_filter = ""
    if shelf_filter == "Lieblingsbücher":
        visible = [book for book in books if book.favorite and book.status != "Merkliste"]
    elif shelf_filter:
        visible = [book for book in books if book.status == shelf_filter]
    else:
        visible = [book for book in books if book.status != "Merkliste"]
    year, years, completed = year_data()
    return render_template("home.html", books=visible, reading=reading, year=year,
                           years=years, count=len(completed), shelf_filter=shelf_filter,
                           manual_url=url_for("create_book"))


def metadata_token():
    return URLSafeTimedSerializer(app.secret_key, salt="rosenlog-catalog-selection")


def identity(book):
    return {"title": book.title, "authors": book.authors, "isbn": book.isbn}


def existing_match(book, saved):
    return next((entry for entry in saved if entry.book_id == journal_id(book)
                 or entry.book_id == book["book_id"] or same_book(book, identity(entry))), None)


def translate_description(text):
    if not text:
        return text
    try:
        return german_translation(text, description_language(text))
    except (requests.RequestException, ValueError, KeyError, IndexError):
        flash("Die automatische deutsche Übersetzung war gerade nicht verfügbar. Du kannst sie beim Buch erneut abrufen.")
        return text


@app.get("/suche")
def search():
    query = request.args.get("q", "").strip()[:200]
    error = ""
    results = []
    if query:
        try:
            results = search_books(query)
        except requests.RequestException:
            error = "Die Buchsuche ist gerade nicht erreichbar."
    saved = db.session.execute(db.select(Book)).scalars().all()
    signer = metadata_token()
    for book in results:
        candidates = book.pop("candidates")
        book["existing"] = existing_match(book, saved)
        book["token"] = signer.dumps(candidates[:12])
    return render_template("search.html", q=query, results=results, error=error,
                           manual_url=url_for("create_book", titel=query))


@app.post("/import")
def import_book():
    status = request.form.get("status")
    if status not in {"Ungelesen", "Merkliste"}:
        abort(400)
    try:
        candidates = metadata_token().loads(request.form.get("selection", ""), max_age=1800)
    except BadData:
        flash("Das Suchergebnis ist abgelaufen. Bitte suche das Buch erneut.")
        return redirect(url_for("search", q=request.form.get("q", "")[:200]))
    values = enrich_book(candidates)
    saved = db.session.execute(db.select(Book)).scalars().all()
    existing = existing_match(values, saved)
    if existing is not None:
        flash("Dieses Buch ist bereits in Olivias Reading Journal.")
        return redirect(url_for("edit", book_pk=existing.id))
    values["book_id"] = journal_id(values)
    values["description"] = translate_description(values["description"])
    book = Book(**values, status=status)
    db.session.add(book)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("Dieses Buch ist bereits in Olivias Reading Journal.")
        return redirect(url_for("search", q=request.form.get("q", "")[:200]))
    flash("Zur Merkliste hinzugefügt." if status == "Merkliste" else "Ins Regal gestellt.")
    return redirect(url_for("wishlist" if status == "Merkliste" else "home"))


@app.post("/buch/<int:book_pk>/metadaten")
def refresh_metadata(book_pk):
    book = db.get_or_404(Book, book_pk)
    additions = supplement_book(identity(book) | {"cover": book.cover, "description": book.description})
    if additions:
        for field, value in additions.items():
            setattr(book, field, value)
        db.session.commit()
        flash("Fehlende Angaben aus einer geprüften Buchquelle ergänzt.")
        return redirect(url_for("edit", book_pk=book_pk))
    query = book.isbn or " ".join(filter(None, (book.title, book.authors)))
    try:
        results = search_books(query)
    except requests.RequestException:
        results = []
    match = next((item for item in results if same_book(item, identity(book))), None)
    if match:
        data = enrich_book(match["candidates"])
        for field in ("isbn", "authors", "cover", "genre", "pages", "language"):
            if not getattr(book, field) and data[field]:
                setattr(book, field, data[field])
        if not book.description or description_language(book.description) != "de":
            book.description = translate_description(data["description"] or book.description)
        flash("Verfügbare Metadaten wurden geprüft. Vorhandene Angaben bleiben erhalten.")
    elif book.description and description_language(book.description) != "de":
        book.description = translate_description(book.description)
    else:
        flash("Die Kataloge lieferten keine zusätzlichen Angaben für dieses Buch.")
    db.session.commit()
    return redirect(url_for("edit", book_pk=book_pk))


def parse_number(value):
    if not re.fullmatch(r"[0-9]{1,6}", value):
        raise ValueError
    return int(value)


@app.post("/buch/<int:book_pk>/fortschritt")
def progress(book_pk):
    book = db.get_or_404(Book, book_pk)
    if book.status != "Lese ich":
        abort(409)
    try:
        page = parse_number(request.form.get("current_page", ""))
        if book.pages is not None and page > book.pages:
            raise ValueError
    except ValueError:
        flash("Bitte gib eine gültige Seitenzahl ein.")
    else:
        book.current_page = page
        if request.form.get("finish") == "yes" or book.pages and page == book.pages:
            book.status = "Gelesen"
            book.finished_on = today()
            if book.pages:
                book.current_page = book.pages
        db.session.commit()
        flash("Lesefortschritt gespeichert.")
    return redirect(url_for("home"))


@app.route("/buch/neu", methods=["GET", "POST"])
def create_book():
    book = Book(book_id="manual:" + secrets.token_hex(16),
                title=request.args.get("titel", "").strip()[:250],
                status="Ungelesen", current_page=0)
    return book_form(book, creating=True)


@app.route("/buch/<int:book_pk>/bearbeiten", methods=["GET", "POST"])
def edit(book_pk):
    return book_form(db.get_or_404(Book, book_pk), creating=False)


def book_form(book, creating):
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        authors = request.form.get("authors", "").strip()
        status = request.form.get("status")
        pages_value = request.form.get("pages", "").strip()
        isbn_value = request.form.get("isbn", book.isbn or "").strip()
        isbn = canonical_isbn(isbn_value)
        rating = request.form.get("rating", "")
        cover = request.form.get("cover", "").strip()
        favorite = request.form.get("favorite") == "yes"
        try:
            cover_url = urlsplit(cover)
            if cover and (cover_url.scheme != "https" or not cover_url.hostname or cover_url.username):
                raise ValueError
            pages = parse_number(pages_value) if pages_value else None
            if (not title or status not in STATUSES or pages == 0
                    or isbn_value and not isbn or rating not in ("", "1", "2", "3", "4", "5")):
                raise ValueError
            finished = None
            if status == "Gelesen":
                value = request.form.get("finished_on", "")
                finished = date.fromisoformat(value) if value else today()
                if finished > today():
                    raise ValueError
        except ValueError:
            flash("Bitte prüfe Titel, Seitenzahl, ISBN, Status, Abschlussdatum und die HTTPS-Adresse des Covers.")
            return render_template("edit.html", book=book, statuses=STATUSES,
                                   values=request.form, creating=creating), 400

        if creating:
            candidate = {"book_id": book.book_id, "title": title, "authors": authors, "isbn": isbn}
            saved = db.session.execute(db.select(Book)).scalars().all()
            existing = existing_match(candidate, saved)
            if existing is not None:
                flash("Dieses Buch ist bereits in Olivias Reading Journal. Hier kannst du den vorhandenen Eintrag ergänzen.")
                return redirect(url_for("edit", book_pk=existing.id))
            book.book_id = journal_id(candidate)
            db.session.add(book)

        book.title, book.authors, book.status, book.pages = title, authors, status, pages
        book.isbn, book.cover = isbn, cover
        book.finished_on, book.rating = finished, int(rating) if rating else None
        if favorite and book.favorite is None:
            book.favorite = Favorite()
        elif not favorite and book.favorite is not None:
            book.favorite = None
        if pages is not None:
            book.current_page = pages if status == "Gelesen" else min(book.current_page, pages)
        description = request.form.get("description", "").strip()
        if description != book.description:
            book.description = translate_description(description)
        for field in ("genre", "tags", "notes"):
            setattr(book, field, request.form.get(field, "").strip())
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            if not creating:
                raise
            existing = db.session.execute(db.select(Book).filter_by(
                book_id=journal_id(candidate))).scalar_one_or_none()
            if existing is None:
                raise
            flash("Dieses Buch ist bereits in Olivias Reading Journal.")
            return redirect(url_for("edit", book_pk=existing.id))
        flash("Buch angelegt." if creating else "Änderungen gespeichert.")
        return redirect(url_for("wishlist" if status == "Merkliste" else "home"))
    return render_template("edit.html", book=book, statuses=STATUSES,
                           values=None, creating=creating)


@app.post("/buch/<int:book_pk>/ins-regal")
def move_to_shelf(book_pk):
    book = db.get_or_404(Book, book_pk)
    if book.status != "Merkliste":
        abort(409)
    book.status = "Ungelesen"
    db.session.commit()
    flash("Ins Regal gestellt.")
    return redirect(url_for("wishlist"))


@app.post("/buch/<int:book_pk>/loeschen")
def delete(book_pk):
    book = db.get_or_404(Book, book_pk)
    return_to = "wishlist" if book.status == "Merkliste" else "home"
    db.session.delete(book)
    db.session.commit()
    flash("Buch entfernt.")
    return redirect(url_for(return_to))


@app.get("/merkliste")
def wishlist():
    books = db.session.execute(db.select(Book).where(Book.status == "Merkliste")
                               .order_by(Book.id.desc())).scalars().all()
    return render_template("wishlist.html", books=books)


def ranking(books, field):
    counts = Counter()
    labels = {}
    for book in books:
        unique = {}
        for value in (getattr(book, field) or "").split(","):
            label = value.strip()
            if label:
                unique.setdefault(label.casefold(), label)
        if field == "genre" and not unique:
            unique["ohne genre"] = "Ohne Genre"
        counts.update(unique.keys())
        for key, label in unique.items():
            labels.setdefault(key, label)
    return [(labels[key], counts[key]) for key in sorted(counts, key=lambda key: (-counts[key], key))]


@app.get("/statistik")
def stats():
    year, years, books = year_data()
    return render_template("stats.html", year=year, years=years, books=books,
                           pages=sum(book.pages or 0 for book in books),
                           missing=sum(not book.pages for book in books),
                           authors=ranking(books, "authors")[:10], genres=ranking(books, "genre"))


def shelf_ornaments(book_count):
    positions = list(range(book_count))
    random.shuffle(positions)
    ornaments = {}
    kinds = ("support", "candle", "cat", "owl")
    available = []
    limit = (book_count + 4) // 5
    for position in positions:
        if len(ornaments) == limit:
            break
        if position - 1 in ornaments or position + 1 in ornaments:
            continue
        if not available:
            available = random.sample(kinds, len(kinds))
        ornaments[position] = available.pop()
    return ornaments


def shelf_context():
    completed = db.session.execute(db.select(Book).where(Book.status == "Gelesen")).scalars().all()
    years = sorted({book.finished_on.year for book in completed if book.finished_on}, reverse=True)
    year = request.args.get("jahr", type=int)
    if year not in years:
        year = None

    labels = {}
    book_genres = {}
    for book in completed:
        genres = {value.strip() for value in (book.genre or "").split(",") if value.strip()}
        book_genres[book.id] = {value.casefold() for value in genres} or {""}
        for label in sorted(genres):
            labels.setdefault(label.casefold(), label)
        if not genres:
            labels.setdefault("", "Ohne Genre")

    choices = [(key, label) for key, label in labels.items() if key]
    choices.sort(key=lambda choice: choice[1].casefold())
    if "" in labels:
        choices.append(("-ohne-genre-", labels[""]))
    selected_genre = request.args.get("genre", "").strip().casefold()
    if selected_genre not in {key for key, _ in choices}:
        selected_genre = ""
    genre_key = "" if selected_genre == "-ohne-genre-" else selected_genre
    books = [book for book in completed
             if (year is None or book.finished_on and book.finished_on.year == year)
             and (not selected_genre or genre_key in book_genres[book.id])]
    german_letters = str.maketrans("äöü", "aou")
    books.sort(key=lambda book: (book.title.casefold().translate(german_letters),
                                 (book.authors or "").casefold(), book.id))
    return dict(year=year, years=years, books=books, genres=choices,
                selected_genre=selected_genre, ornaments=shelf_ornaments(len(books)))


@app.get("/regal")
def shelf():
    return render_template("shelf.html", share=db.session.get(ShareLink, 1), **shelf_context())


@app.post("/regal/leselink")
def rotate_share():
    share = db.session.get(ShareLink, 1)
    if share is None:
        share = ShareLink(id=1)
        db.session.add(share)
    share.token = secrets.token_urlsafe(32)
    db.session.commit()
    return redirect(url_for("shelf"))


@app.get("/lesen/<token>")
def shared_shelf(token):
    share = db.session.get(ShareLink, 1)
    if share is None or not secrets.compare_digest(share.token.encode(), token.encode()):
        abort(404)
    return render_template("shelf.html", guest=True, **shelf_context())
