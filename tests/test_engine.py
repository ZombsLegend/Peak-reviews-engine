import unittest
from datetime import datetime, timedelta, timezone
from peak_reviews.engine import Engine, invitation, reply_draft


class Collector:
    def __init__(self, fail=False):
        self.messages = []
        self.fail = fail

    def send(self, **message):
        if self.fail:
            raise RuntimeError("provider failure")
        self.messages.append(message)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.db = Engine(":memory:")
        self.addCleanup(self.db.close)
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.biz = self.db.add_business("Sample Shop", "https://example.com/reviews")
        self.contact = self.db.add_contact(self.biz, "email", "sample@example.com",
                                           consent=True, now=self.now)

    def test_consent_required(self):
        c = self.db.add_contact(self.biz, "sms", "+15555550100")
        with self.assertRaises(ValueError):
            self.db.schedule(self.biz, c, "a", self.now)

    def test_duplicate_event_and_dispatch(self):
        a = self.db.schedule(self.biz, self.contact, "order1", self.now)
        b = self.db.schedule(self.biz, self.contact, "order1", self.now)
        self.assertEqual(a,b)
        delivery = Collector()
        self.assertEqual(self.db.dispatch_due(delivery, now=self.now)["sent"],1)
        self.assertEqual(self.db.dispatch_due(delivery, now=self.now)["sent"],0)
        self.assertEqual(len(delivery.messages),1)
        self.assertEqual(delivery.messages[0]["request_id"],a)

    def test_future_request(self):
        self.db.schedule(self.biz, self.contact, "a", self.now + timedelta(hours=1))
        self.assertEqual(self.db.dispatch_due(Collector(), now=self.now)["sent"],0)

    def test_revoke_cancels_pending(self):
        self.db.schedule(self.biz, self.contact, "a", self.now)
        self.db.revoke(self.biz,self.contact,now=self.now)
        self.assertEqual(self.db.analytics(self.biz)["requests"]["cancelled"],1)
        self.assertEqual(self.db.dispatch_due(Collector(),now=self.now)["sent"],0)
        with self.assertRaises(ValueError):
            self.db.schedule(self.biz,self.contact,"b",self.now)

    def test_tenant_isolation(self):
        other = self.db.add_business("Other shop","https://example.org/reviews")
        with self.assertRaises(ValueError):
            self.db.schedule(other,self.contact,"a",self.now)
        self.db.import_review(self.biz,"sample","1",5,"Great")
        self.assertEqual(self.db.analytics(other)["reviews"],0)

    def test_failure_not_retried_automatically(self):
        self.db.schedule(self.biz,self.contact,"a",self.now)
        self.assertEqual(self.db.dispatch_due(Collector(True),now=self.now)["failed"],1)
        self.assertEqual(self.db.dispatch_due(Collector(),now=self.now)["sent"],0)

    def test_review_dedup_and_analytics(self):
        self.db.import_review(self.biz,"sample","1",5,"Great")
        self.db.import_review(self.biz,"sample","1",3,"Updated")
        self.db.import_review(self.biz,"sample","2",1,"Bad")
        report = self.db.analytics(self.biz)
        self.assertEqual(report["reviews"],2)
        self.assertEqual(report["average_rating"],2)
        self.assertEqual(report["rating_distribution"]["3"],1)

    def test_rating_validation(self):
        for invalid in (0,6,3.5,True):
            with self.assertRaises(ValueError):
                self.db.import_review(self.biz,"sample","1",invalid,"")

    def test_neutral_invitation(self):
        msg = invitation("Shop", "https://example.com/reviews")
        self.assertIn("positive or negative", msg)
        self.assertIn("https://example.com/reviews",msg)
        self.assertNotIn("five stars",msg)
        self.assertIn("Thank you",reply_draft(1))

    def test_timezone_required(self):
        with self.assertRaises(ValueError):
            self.db.schedule(self.biz,self.contact,"a",datetime(2026,1,1))


if __name__ == "__main__":
    unittest.main()
