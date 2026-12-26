"""Run a local demonstration: python -m peak_reviews demo."""
import argparse
import json
from datetime import datetime, timezone
from .engine import Engine, PreviewDelivery, reply_draft


def main():
    parser = argparse.ArgumentParser(description="Peak Reviews local engine")
    parser.add_argument("command", choices=["demo"])
    parser.parse_args()
    engine = Engine(":memory:")
    try:
        now = datetime.now(timezone.utc)
        business = engine.add_business("Example Bakery", "https://example.com/review")
        customer = engine.add_contact(business, "email", "demo@example.com", consent=True, now=now)
        engine.schedule(business, customer, "sample-order-1", now)
        print("Dispatch:", engine.dispatch_due(PreviewDelivery(), now=now))
        engine.import_review(business, "demo", "r1", 5, "Lovely staff", received_at=now)
        engine.import_review(business, "demo", "r2", 3, "Long wait", received_at=now)
        print("Sample analytics:", json.dumps(engine.analytics(business), indent=2))
        print("Example reply draft:", reply_draft(3))
    finally:
        engine.close()


if __name__ == "__main__":
    main()
