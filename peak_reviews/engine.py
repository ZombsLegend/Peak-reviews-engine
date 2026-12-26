"""SQLite-backed, single-worker review request engine."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Protocol
from urllib.parse import urlsplit
from uuid import uuid4

UTC = timezone.utc


def timestamp(value=None):
    value = value or datetime.now(UTC)
    if value.tzinfo is None:
        raise ValueError("Use a timezone-aware datetime")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


class Delivery(Protocol):
    """Implementations must deduplicate sends by request_id."""

    def send(self, *, request_id: str, channel: str, destination: str,
             message: str) -> None: ...


class PreviewDelivery:
    """Development-only delivery adapter; prints to stdout, never sends."""

    def send(self, **kwargs):
        print(f"PREVIEW {kwargs['request_id']} ({kwargs['channel']}): "
              f"{kwargs['message']}")


SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS businesses (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, review_url TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contacts (
    id TEXT PRIMARY KEY, business_id TEXT NOT NULL REFERENCES businesses(id),
    channel TEXT NOT NULL CHECK(channel IN ('email','sms')),
    destination TEXT NOT NULL, consent_at TEXT, revoked_at TEXT,
    UNIQUE(business_id,channel,destination), UNIQUE(id,business_id)
);
CREATE TABLE IF NOT EXISTS requests (
    id TEXT PRIMARY KEY, business_id TEXT NOT NULL, contact_id TEXT NOT NULL,
    event_key TEXT NOT NULL, due_at TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'queued' CHECK(state IN
        ('queued','processing','sent','failed','cancelled')),
    attempts INTEGER NOT NULL DEFAULT 0, sent_at TEXT,
    FOREIGN KEY(contact_id,business_id) REFERENCES contacts(id,business_id),
    UNIQUE(business_id,contact_id,event_key)
);
CREATE INDEX IF NOT EXISTS requests_due ON requests(state,due_at);
CREATE TABLE IF NOT EXISTS reviews (
    business_id TEXT NOT NULL REFERENCES businesses(id), source TEXT NOT NULL,
    external_id TEXT NOT NULL, rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
    review_text TEXT NOT NULL, received_at TEXT NOT NULL,
    PRIMARY KEY(business_id,source,external_id)
);
"""


def invitation(name, url):
    # Identical invitation for every consenting customer, regardless of sentiment.
    return (f"Thank you for visiting {name}. We welcome your honest feedback, "
            f"positive or negative. If you would like to leave a review: {url}. "
            "You can unsubscribe by contacting the business.")


def reply_draft(rating):
    if not isinstance(rating, int) or not 1 <= rating <= 5:
        raise ValueError("Rating must be an integer from 1 to 5")
    if rating >= 4:
        return "Thank you for sharing your experience. We appreciate your feedback!"
    return ("Thank you for sharing your experience. We're sorry it did not meet "
            "your expectations. We would welcome the opportunity to learn more "
            "through our usual contact channels.")


class Engine:
    def __init__(self, path="peak_reviews.sqlite3"):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def add_business(self, name, review_url):
        url = urlsplit(review_url)
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise ValueError("Review URL must be a public HTTPS URL")
        if not name.strip():
            raise ValueError("Business name required")
        ident = uuid4().hex
        self.db.execute("INSERT INTO businesses VALUES(?,?,?)",
                        (ident, name.strip(), review_url))
        return ident

    def add_contact(self, business_id, channel, destination, *, consent=False, now=None):
        if channel not in ("email", "sms") or not destination.strip():
            raise ValueError("Valid channel and destination required")
        destination = destination.strip()
        ident = uuid4().hex
        self.db.execute("INSERT INTO contacts VALUES(?,?,?,?,?,NULL)",
                        (ident, business_id, channel, destination,
                         timestamp(now) if consent else None))
        return ident

    def revoke(self, business_id, contact_id, *, now=None):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute("UPDATE contacts SET revoked_at=? WHERE business_id=? AND id=?",
                            (timestamp(now), business_id, contact_id))
            self.db.execute("""UPDATE requests SET state='cancelled'
                WHERE business_id=? AND contact_id=? AND state='queued'""",
                            (business_id, contact_id))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def schedule(self, business_id, contact_id, event_key, due_at):
        if not event_key.strip():
            raise ValueError("Event key required")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            contact = self.db.execute("""SELECT consent_at,revoked_at FROM contacts
                WHERE id=? AND business_id=?""", (contact_id, business_id)).fetchone()
            if not contact or not contact["consent_at"] or contact["revoked_at"]:
                raise ValueError("Active channel consent is required")
            ident = uuid4().hex
            self.db.execute("""INSERT OR IGNORE INTO requests
                (id,business_id,contact_id,event_key,due_at) VALUES(?,?,?,?,?)""",
                            (ident,business_id,contact_id,event_key,timestamp(due_at)))
            row = self.db.execute("""SELECT id FROM requests WHERE business_id=?
                AND contact_id=? AND event_key=?""",
                                  (business_id,contact_id,event_key)).fetchone()
            self.db.commit()
            return row["id"]
        except BaseException:
            self.db.rollback()
            raise

    def dispatch_due(self, delivery: Delivery, *, now=None, limit=100):
        """Claim due requests and dispatch once; failed/ambiguous sends need review.

        One worker only. A crash may leave a processing request; never automatically
        retry it without reconciling the delivery provider's idempotency record.
        """
        if not 1 <= limit <= 1000:
            raise ValueError("Limit must be between 1 and 1000")
        clock = timestamp(now)
        result = {"sent": 0, "failed": 0, "cancelled": 0}
        rows = self.db.execute("""SELECT id FROM requests WHERE state='queued'
            AND due_at<=? ORDER BY due_at,id LIMIT ?""", (clock,limit)).fetchall()
        for item in rows:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                row = self.db.execute("""SELECT r.*,c.channel,c.destination,c.consent_at,
                    c.revoked_at,b.name,b.review_url FROM requests r
                    JOIN contacts c ON c.id=r.contact_id
                    JOIN businesses b ON b.id=r.business_id
                    WHERE r.id=? AND r.state='queued'""", (item["id"],)).fetchone()
                if not row:
                    self.db.commit()
                    continue
                if not row["consent_at"] or row["revoked_at"]:
                    self.db.execute("UPDATE requests SET state='cancelled' WHERE id=?", (row["id"],))
                    self.db.commit()
                    result["cancelled"] += 1
                    continue
                self.db.execute("""UPDATE requests SET state='processing',
                    attempts=attempts+1 WHERE id=?""", (row["id"],))
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise
            # Recheck revocation after claim, immediately before the external call.
            current = self.db.execute("SELECT revoked_at FROM contacts WHERE id=?",
                                      (row["contact_id"],)).fetchone()
            if current["revoked_at"]:
                self.db.execute("UPDATE requests SET state='cancelled' WHERE id=?", (row["id"],))
                result["cancelled"] += 1
                continue
            try:
                delivery.send(request_id=row["id"], channel=row["channel"],
                              destination=row["destination"],
                              message=invitation(row["name"],row["review_url"]))
            except Exception:
                self.db.execute("UPDATE requests SET state='failed' WHERE id=?", (row["id"],))
                result["failed"] += 1
            else:
                self.db.execute("UPDATE requests SET state='sent',sent_at=? WHERE id=?",
                                (timestamp(now),row["id"]))
                result["sent"] += 1
        return result

    def import_review(self, business_id, source, external_id, rating, text, *, received_at=None):
        if type(rating) is not int or not 1 <= rating <= 5:
            raise ValueError("Rating must be an integer from 1 to 5")
        if not source.strip() or not external_id.strip():
            raise ValueError("Source and external ID required")
        self.db.execute("""INSERT INTO reviews VALUES(?,?,?,?,?,?)
            ON CONFLICT(business_id,source,external_id) DO UPDATE SET
            rating=excluded.rating,review_text=excluded.review_text""",
                        (business_id,source,external_id,rating,text,timestamp(received_at)))

    def analytics(self, business_id):
        counts = {str(i): 0 for i in range(1,6)}
        for row in self.db.execute("""SELECT rating,COUNT(*) n FROM reviews
            WHERE business_id=? GROUP BY rating""", (business_id,)):
            counts[str(row["rating"])] = row["n"]
        total = sum(counts.values())
        requests = {s: 0 for s in ("queued","processing","sent","failed","cancelled")}
        for row in self.db.execute("""SELECT state,COUNT(*) n FROM requests
            WHERE business_id=? GROUP BY state""", (business_id,)):
            requests[row["state"]] = row["n"]
        return {"reviews": total, "average_rating": round(sum(int(k)*v for k,v in counts.items())/total,2)
                if total else None, "rating_distribution": counts, "requests": requests}
