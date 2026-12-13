"""Verify that Premium cancellation ends renewal without ending current access."""

import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import stripe
from flask import Flask

import siteapp
from siteapp.db import get_db
from siteapp.constants import SUBSCRIPTION_TERMS_VERSION


class BillingCancellation(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)

        def isolated_app(*args, **kwargs):
            kwargs["instance_path"] = directory.name
            return Flask(*args, **kwargs)

        with patch.object(siteapp, "Flask", isolated_app), patch.object(siteapp, "load_local_environment"), \
                patch.dict("os.environ", DATABASE_URL="", SECRET_KEY="test"):
            self.app = siteapp.create_app()
        self.app.config.update(
            TESTING=True, SESSION_COOKIE_SECURE=False, STRIPE_SECRET_KEY="sk_test",
            STRIPE_WEBHOOK_SECRET="whsec_test"
        )
        self.client = self.app.test_client()
        with self.app.app_context():
            database = get_db()
            database.execute(
                """INSERT INTO users (
                       username, password_hash, email_verified, subscription_plan,
                                  subscription_status, email, stripe_customer_id, stripe_subscription_id
                              ) VALUES ('member', 'unused', 1, 'premium', 'active',
                                        'member@example.com', 'cus_test', 'sub_test')"""
            )
            database.commit()
        self.app.config["ADMIN_NOTIFICATION_EMAIL"] = "admin@example.com"
        with self.client.session_transaction() as session:
            session.update(user_id=1, session_version=0, csrf_token="test")

    def test_checkout_requires_ten_dollar_monthly_price(self):
        self.app.config.update(STRIPE_PREMIUM_PRICE_ID="price_monthly", PUBLIC_BASE_URL="https://example.org")
        with self.app.app_context():
            get_db().execute("UPDATE users SET subscription_plan = 'free', subscription_status = 'canceled'")
            get_db().commit()
        self.assertIn(b"Get Premium", self.client.get("/subscription").data)
        self.assertIn(b"Subscription payments are nonrefundable", self.client.get("/subscription").data)
        self.assertIn(b"$10/month", self.client.get("/subscription").data)
        price = dict(active=True, currency="usd", unit_amount=500, recurring={"interval": "month"})
        with patch.object(stripe.Price, "retrieve", return_value=price), patch.object(
            stripe.checkout.Session, "create", return_value=SimpleNamespace(url="https://checkout.stripe.com/test")
        ) as checkout:
            for values in ({}, {"subscription_terms": "outdated"}):
                rejected = self.client.post("/subscription/checkout", data={"csrf_token": "test", **values},
                                            follow_redirects=True)
                self.assertIn(b"Review and accept", rejected.data)
                checkout.assert_not_called()
            for amount in (500, 1000):
                price["unit_amount"] = amount
                response = self.client.post("/subscription/checkout", data={"csrf_token": "test", "subscription_terms": SUBSCRIPTION_TERMS_VERSION})
                if amount == 500:
                    self.assertEqual(response.location, "/subscription")
                    checkout.assert_not_called()
            checkout.assert_called_once()
            consent = checkout.call_args.kwargs["metadata"]
            self.assertEqual(consent["terms_version"], SUBSCRIPTION_TERMS_VERSION)
            self.assertTrue(consent["terms_accepted_at"])
            self.assertEqual(consent, checkout.call_args.kwargs["subscription_data"]["metadata"])
            self.assertEqual(checkout.call_args.kwargs["line_items"], [{"price": "price_monthly", "quantity": 1}])

    def test_public_subscription_terms(self):
        page = self.app.test_client().get("/subscription-terms")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"$10 USD per month", page.data)
        self.assertIn(b"Confirm cancellation", page.data)
        self.assertIn(b"eligible for a refund of that charge", page.data)

    def cancel(self):
        return self.client.post("/subscription/cancel", data={"csrf_token": "test", "confirm": "cancel"})

    def test_cancellation_stops_renewal_once(self):
        page = self.client.get("/subscription")
        self.assertIn("Confirm cancellation", page.get_data(as_text=True))
        self.assertIn("form-action 'self' https://billing.stripe.com;", page.headers["Content-Security-Policy"])
        with patch.object(stripe.Subscription, "retrieve", return_value={
            "customer": "cus_test", "status": "active"
        }) as retrieve, patch.object(stripe.Subscription, "modify", return_value={
            "cancel_at_period_end": True
        }) as modify:
            self.assertEqual(self.cancel().location, "/subscription")
            self.cancel()
            retrieve.assert_called_once_with("sub_test")
            modify.assert_called_once_with("sub_test", cancel_at_period_end=True)
        page = self.client.get("/subscription").get_data(as_text=True)
        self.assertIn("Cancellation scheduled", page)
        self.assertNotIn("Confirm cancellation", page)
        self.assertIn("Premium is active", page)

    def test_requires_confirmation_and_matching_customer(self):
        with patch.object(stripe.Subscription, "retrieve", return_value={
            "customer": "cus_other", "status": "active"
        }) as retrieve, patch.object(stripe.Subscription, "modify") as modify:
            self.client.post("/subscription/cancel", data={"csrf_token": "test"})
            retrieve.assert_not_called()
            self.cancel()
            retrieve.assert_called_once()
            modify.assert_not_called()

    def test_stripe_failure_does_not_change_membership(self):
        with patch(
            "siteapp.routes_billing.stripe.Subscription.retrieve",
            side_effect=stripe.StripeError("Stripe unavailable"),
        ):
            response = self.cancel()

        self.assertEqual(response.location, "/subscription")
        with self.app.app_context():
            user = get_db().execute(
                "SELECT subscription_plan, stripe_cancel_at_period_end FROM users WHERE id = 1"
            ).fetchone()
            self.assertEqual(user["subscription_plan"], "premium")
            self.assertEqual(user["stripe_cancel_at_period_end"], 0)
        page = self.client.get("/subscription").get_data(as_text=True)
        self.assertIn("couldn&#39;t confirm cancellation", page)

    @patch.object(stripe.Invoice, "list")
    def test_payment_history_uses_logged_in_customer(self, invoices):
        invoices.return_value = {"has_more": True, "data": [{
            "id": "in_test", "amount_paid": 500, "currency": "usd",
            "status_transitions": {"paid_at": 1735689600},
            "hosted_invoice_url": "https://invoice.stripe.com/i/test",
        }]}
        page = self.client.get("/subscription?history=1&customer=cus_other").get_data(as_text=True)
        invoices.assert_called_once_with(api_key="sk_test", customer="cus_test", status="paid", limit=10)
        for value in ("Jan 01, 2025", "5.00 USD", "https://invoice.stripe.com/i/test", "after=in_test"):
            self.assertIn(value, page)
        invoices.return_value = {"has_more": False, "data": []}
        page = self.client.get("/subscription?history=1&after=in_test")
        self.assertEqual(invoices.call_args.kwargs["starting_after"], "in_test")
        self.assertIn(b"No paid invoices", page.data)
        invoices.side_effect = stripe.StripeError("Unavailable")
        page = self.client.get("/subscription?history=1")
        self.assertIn(b"Try again", page.data)
        self.assertIn(b"Cancel membership", page.data)

    def test_manage_billing_is_available_after_membership_ends(self):
        with self.app.app_context():
            get_db().execute(
                "UPDATE users SET subscription_plan = 'free', subscription_status = 'canceled', "
                "stripe_subscription_id = NULL WHERE id = 1"
            )
            get_db().commit()

        page = self.client.get("/subscription").get_data(as_text=True)
        self.assertIn('action="/subscription/portal"', page)
        self.assertIn("Manage billing", page)
        self.assertNotIn('action="/subscription/cancel"', page)

        with patch(
            "siteapp.routes_billing.stripe.billing_portal.Session.create",
            return_value=SimpleNamespace(url="https://billing.stripe.com/session/test"),
        ) as create_session:
            response = self.client.post(
                "/subscription/portal", data={"csrf_token": "test"}
            )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.location, "https://billing.stripe.com/session/test")
        create_session.assert_called_once()
        self.assertEqual(create_session.call_args.kwargs["customer"], "cus_test")

    def test_premium_countdown(self):
        for seconds, canceled, expected in [
            (86401, 0, "2 days left in this billing period"),
            (3600, 1, "1 day left of Premium access"),
            (-1, 0, "Refresh billing status"),
        ]:
            with self.subTest(seconds=seconds), self.app.app_context():
                db = get_db()
                db.execute("UPDATE users SET stripe_current_period_end = ?, stripe_cancel_at_period_end = ? WHERE id = 1",
                           (time.time() + seconds, canceled))
                db.commit()
                page = self.client.get("/subscription").get_data(as_text=True)
                self.assertIn(expected, page)
                if seconds > 0:
                    self.assertIn("Access ends" if canceled else "Renews", page)
                else:
                    self.assertNotIn("premium-duration", page)

    def test_stripe_webhook_preserves_access_for_scheduled_cancellation(self):
        period_end = int(time.time()) + 30 * 24 * 60 * 60
        event = {
            "id": "evt_cancel_scheduled",
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "id": "sub_test",
                    "customer": "cus_test",
                    "status": "active",
                    "cancel_at_period_end": True,
                    "items": {"data": [{"current_period_end": period_end}]},
                    "metadata": {"user_id": "1"},
                }
            },
        }
        with patch("siteapp.routes_billing.stripe.Webhook.construct_event", return_value=event):
            response = self.client.post(
                "/stripe/webhook",
                data=b"{}",
                headers={"Stripe-Signature": "test"},
            )

        self.assertEqual(response.status_code, 200)
        with self.app.app_context():
            user = get_db().execute(
                """SELECT subscription_plan, subscription_status,
                          stripe_cancel_at_period_end, stripe_current_period_end
                   FROM users WHERE id = 1"""
            ).fetchone()
            self.assertEqual(user["subscription_plan"], "premium")
            self.assertEqual(user["subscription_status"], "active")
            self.assertEqual(user["stripe_cancel_at_period_end"], 1)
            self.assertEqual(user["stripe_current_period_end"], period_end)

    def test_paid_subscription_invoice_emails_admin_once(self):
        invoice = {
            "id": "in_paid_test",
            "amount_paid": 500,
            "currency": "usd",
            "customer": "cus_test",
            "parent": {
                "subscription_details": {"subscription": "sub_test"},
            },
        }
        event = {
            "id": "evt_paid_test",
            "type": "invoice.paid",
            "data": {"object": invoice},
        }
        with patch(
            "siteapp.routes_billing.stripe.Webhook.construct_event",
            side_effect=[event, event],
        ), patch("siteapp.routes_billing.send_email", return_value=True) as send:
            for _ in range(2):
                response = self.client.post(
                    "/stripe/webhook",
                    data=b"{}",
                    headers={"Stripe-Signature": "test"},
                )
                self.assertEqual(response.status_code, 200)

        send.assert_called_once()
        recipient, subject, body = send.call_args.args
        self.assertEqual(recipient, "admin@example.com")
        self.assertEqual(subject, "New subscription payment received")
        self.assertIn("member@example.com", body)
        self.assertIn("5.00 USD", body)
        self.assertIn("sub_test", body)

    def test_failed_payment_notification_is_retried_by_stripe(self):
        event = {
            "id": "evt_paid_retry",
            "type": "invoice.paid",
            "data": {
                "object": {
                    "id": "in_retry",
                    "amount_paid": 500,
                    "currency": "usd",
                    "customer": "cus_test",
                    "subscription": "sub_test",
                }
            },
        }
        with patch(
            "siteapp.routes_billing.stripe.Webhook.construct_event", return_value=event
        ), patch("siteapp.routes_billing.send_email", return_value=False):
            response = self.client.post(
                "/stripe/webhook",
                data=b"{}",
                headers={"Stripe-Signature": "test"},
            )

        self.assertEqual(response.status_code, 503)
        with self.app.app_context():
            count = get_db().execute(
                "SELECT COUNT(*) FROM stripe_webhook_events WHERE event_id = ?",
                ("evt_paid_retry",),
            ).fetchone()[0]
            self.assertEqual(count, 0)

    def test_zero_amount_subscription_invoice_does_not_notify_admin(self):
        event = {
            "id": "evt_zero_test",
            "type": "invoice.paid",
            "data": {
                "object": {
                    "id": "in_zero",
                    "amount_paid": 0,
                    "currency": "usd",
                    "customer": "cus_test",
                    "subscription": "sub_test",
                }
            },
        }
        with patch(
            "siteapp.routes_billing.stripe.Webhook.construct_event", return_value=event
        ), patch("siteapp.routes_billing.send_email") as send:
            response = self.client.post(
                "/stripe/webhook",
                data=b"{}",
                headers={"Stripe-Signature": "test"},
            )

        self.assertEqual(response.status_code, 200)
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
