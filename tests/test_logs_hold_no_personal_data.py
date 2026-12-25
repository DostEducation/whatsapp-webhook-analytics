"""Send webhooks through the whole function and read everything it logs.

Run with: python -m unittest discover tests
Uses an in-memory database, or an empty one named in TEST_DATABASE_URI.
"""

import io
import logging
import os
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# Set before the app is imported, so that a local .env is never used.
os.environ["SQLALCHEMY_DATABASE_URI"] = os.environ.get("TEST_DATABASE_URI", "sqlite://")
os.environ["LOGGING_LEVEL"] = "DEBUG"

import functions_framework  # noqa: E402
from sqlalchemy import BigInteger  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402

from api import app, db, models  # noqa: E402
from api.utils.loggingutils import user_for_log  # noqa: E402

# Made up for these tests.
PHONE = "911000006700"
NAME = "Asha Testname"
ANSWER = "my-private-answer"
QUESTION = "my-private-question"
ASK = "my-private-message"
PERSONAL = [PHONE, PHONE[-10:], NAME, ANSWER, QUESTION, ASK]


@compiles(BigInteger, "sqlite")
def _big_integer(type_: Any, compiler: Any, **kwargs: Any) -> str:
    return "INTEGER"  # SQLite numbers rows by itself only for this type.


def webhook(**changes: Any) -> dict[str, Any]:
    payload = {
        "flow_uuid": "flow-1",
        "flow_name": "Bol Saathi AI - Open Q&A",
        "flow_type": "activity",
        "flow_status": "sent",
        "activity_1_started": "yes",
        "indicator_question_1": QUESTION,
        "indicator_question_1_response": ANSWER,
        "user_ask": ASK,
        "ai_response": ASK,
        "contact": {
            "id": "77",
            "name": NAME,
            "phone": PHONE,
            "fields": {
                "child_age": {"value": ANSWER},
                "bad-key!": {"value": ANSWER},
            },
        },
    }
    payload.update(changes)
    return payload


class LogsHoldNoPersonalData(unittest.TestCase):
    def setUp(self) -> None:
        self.client = functions_framework.create_app(
            "handle_payload", str(ROOT / "main.py")
        ).test_client()
        self.context = app.app_context()
        self.context.push()
        db.create_all()
        self.output = io.StringIO()
        self.handler = logging.StreamHandler(self.output)
        logging.getLogger().addHandler(self.handler)
        logging.getLogger().setLevel(logging.DEBUG)

    def tearDown(self) -> None:
        logging.getLogger().removeHandler(self.handler)
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def send(self, payload: dict[str, Any], status: int = 200) -> str:
        """Send one webhook and return what it logged."""
        self.output.seek(0)
        self.output.truncate()
        response = self.client.post("/", json=payload)
        self.assertEqual(response.status_code, status)
        logged = self.output.getvalue()
        for value in PERSONAL:
            self.assertNotIn(value, logged)
        return logged

    def last_webhook_id(self) -> int:
        db.session.rollback()
        return db.session.query(db.func.max(models.WebhookTransactionLog.id)).scalar()

    def test_a_normal_webhook(self) -> None:
        logged = self.send(webhook())

        user = "******6700 (user id 1)"
        self.assertIn(f"Created a new user entry for {user}", logged)
        self.assertIn(f"Created a user flow log for {user}", logged)
        self.assertIn(f"Captured user activity for {user}", logged)
        self.assertIn(f"Captured indicator responses for {user}", logged)
        self.assertIn(f"Captured message transactions for {user}", logged)
        self.assertIn(f"Found a contact variable bad-key! for {user}", logged)
        # The data itself is still saved.
        saved = models.UserIndicatorResponses.query.one()
        self.assertEqual(saved.indicator_question_response, ANSWER)
        self.assertEqual(str(saved.user_phone), PHONE[-10:])

    def test_a_second_webhook_from_the_same_user(self) -> None:
        self.send(webhook())
        logged = self.send(webhook(flow_status="completed"))

        self.assertIn("Skipped user creation for ******6700 (user id 1)", logged)
        self.assertIn("Updated user flow log for ******6700 (user id 1)", logged)

    def test_no_indicators(self) -> None:
        payload = webhook()
        del payload["indicator_question_1"], payload["indicator_question_1_response"]

        self.assertIn("No indicator keys found for ******6700", self.send(payload))

    def test_a_phone_that_is_not_a_number(self) -> None:
        contact = webhook()["contact"] | {"phone": f"{PHONE[:-1]}x"}
        logged = self.send(webhook(contact=contact))

        self.assertNotIn(PHONE[3:-1], logged)
        self.assertIn("Error while creating new user. ValueError at api/", logged)
        self.assertIn(f"(webhook log id {self.last_webhook_id()})", logged)

    def test_no_contact(self) -> None:
        payload = webhook()
        del payload["contact"]
        logged = self.send(payload)

        self.assertIn("Exception while handling webhook. KeyError at main.py", logged)
        self.assertIn(f"(webhook log id {self.last_webhook_id()})", logged)

    def test_values_the_database_refuses(self) -> None:
        # A nested value cannot be saved in a text column.
        for name, change, line in (
            # First, because it needs a user who is not saved yet.
            (
                "name",
                {"contact": webhook()["contact"] | {"name": {"first": NAME}}},
                "Error occurred while saving Users",
            ),
            ("message", {"user_ask": {"text": ASK}}, "capturing message transactions"),
            (
                "answer",
                {"indicator_question_1_response": {"text": ANSWER}},
                "Failed to process indicator responses",
            ),
        ):
            with self.subTest(name):
                logged = self.send(webhook(**change))
                self.assertIn(line, logged)
                self.assertIn("(ProgrammingError) at ", logged)

    def test_a_webhook_that_cannot_be_saved(self) -> None:
        def refuse() -> None:
            raise RuntimeError(PHONE)

        with mock.patch.object(db.session, "commit", refuse):
            logged = self.send(webhook())

        self.assertIn("Error occurred while saving WebhookTransactionLog", logged)
        self.assertIn("(webhook not saved)", logged)

    def test_a_body_that_is_not_json(self) -> None:
        response = self.client.post(
            "/", data=f"{{{PHONE}", content_type="application/json"
        )

        self.assertEqual(response.status_code, 400)
        self.assertNotIn(PHONE, self.output.getvalue())


class UserForLog(unittest.TestCase):
    def test_only_a_full_number_shows_its_last_four(self) -> None:
        self.assertEqual(user_for_log(1000006700, 42), "******6700 (user id 42)")
        self.assertEqual(user_for_log(12345, 42), "****** (user id 42)")
        self.assertEqual(user_for_log(None, None), "****** (user id None)")


if __name__ == "__main__":
    unittest.main()
