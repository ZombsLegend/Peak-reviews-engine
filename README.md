# Peak Reviews Engine

A consent-first, open-source starter engine for automated customer feedback
and review management, developed for [Peak Reviews](https://peakreviews.ca/).
It is intended to make the underlying building blocks accessible to small
businesses and developers.

**Status:** early prototype, not production-ready. This is independent of the
live commercial service and does not contain its existing source code or
customer data.

## Quick start

Requires Python 3.11+; no third-party dependencies.

```sh
python -m peak_reviews demo
python -m unittest discover -s tests -v
```

The demo uses an in-memory database, fictional records, and a preview adapter
that does not send real email or SMS.

## Available features

- SQLite business and contact storage, with channel-specific consent records.
- Deduplicated event-based request scheduling and UTC timestamps.
- Consent checks on scheduling and dispatch, with pending-request cancellation.
- Email/SMS delivery interface and a local preview implementation.
- Manual review import with per-business/provider deduplication.
- Rating distribution, average rating and request-state reporting.
- Template-based response drafts for human review (not AI-generated).

## Use as a Python library

```python
from datetime import datetime, timezone
from peak_reviews.engine import Engine, PreviewDelivery

engine = Engine("local.sqlite3")
now = datetime.now(timezone.utc)
business = engine.add_business("Example Shop", "https://example.com/reviews")
contact = engine.add_contact(business, "email", "demo@example.com",
                             consent=True, now=now)
engine.schedule(business, contact, "order-123", now)
engine.dispatch_due(PreviewDelivery(), now=now)
print(engine.analytics(business))
engine.close()
```

Only set consent to true when actual, documented channel-specific permission is
available. Preview delivery marks requests as sent within the test database;
do not use it against a production database.

## Design principles and limitations

Every consenting customer receives the same neutral invitation to share honest
feedback, regardless of satisfaction. There is no review gating, incentive,
fabricated review generation or automatic publication of response drafts.

The engine is a local component, not an authenticated web service. Run a single
worker. A failed or interrupted send may have reached its provider: reconcile
by the request ID before retrying. Live provider adapters must support
idempotency, safe retries, delivery receipts, unsubscribe links/keywords,
rate limits and suppression handling. Revocation and a provider call cannot
be fully atomic across services. Production consent evidence, encryption,
access controls, retention policies, abuse prevention and monitoring are
not implemented. Never commit real contact data or secrets. Canadian messaging
and privacy requirements and platform rules need to be evaluated before launch.

## Roadmap

- [x] Local scheduling, consent and analytics engine
- [x] Preview adapter, review import, unit tests
- [ ] Production-grade delivery outbox, retry/reconciliation and suppression
- [ ] Email and SMS provider adapters with delivery webhooks
- [ ] Authorized review platform integration and scheduled synchronization
- [ ] Authenticated business dashboard and multi-tenant access controls
- [ ] Optional AI-assisted draft responses with human approval and privacy controls
- [ ] Production security, retention, observability and deployment documentation

## Contributing

Bug reports and pull requests are welcome. Explain your change and include
tests for new behavior. Run the test suite before submitting. Use synthetic
data only in fixtures and never share credentials or real customer records.

Licensed under MIT. Peak Reviews branding is not licensed separately by the
software license.
