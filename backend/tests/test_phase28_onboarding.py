import unittest

from bson import ObjectId

from app.db.seeders.seed_business_categories import default_business_categories
from app.services.onboarding_service import (
    build_launch_checks,
    summarize_launch_status,
)
from app.services.qa_service import _phase28_finalized


class Phase28OnboardingTests(unittest.TestCase):
    def test_default_business_categories_include_common_setup_options(self):
        names = {category["name"] for category in default_business_categories()}

        for expected in {
            "Retail Store",
            "Restaurant",
            "Pharmacy",
            "Fashion / Clothing",
            "Services",
            "Grocery",
            "Electronics",
            "Beauty / Salon",
            "Tailor",
            "General Business",
        }:
            self.assertIn(expected, names)

    def test_summarize_launch_status_requires_required_checks_only_for_publish(self):
        checks = [
            {"required": True, "completed": True},
            {"required": True, "completed": True},
            {"required": False, "completed": False},
        ]
        summary = summarize_launch_status(checks, {"websiteStatus": "draft", "status": "draft"})
        self.assertEqual(summary["requiredPercent"], 100)
        self.assertTrue(summary["canPublish"])
        self.assertEqual(summary["status"], "ready_to_publish")

    def test_ordering_check_requires_payment_settings_and_enabled_method(self):
        tenant = {
            "name": "Demo",
            "businessCategoryId": ObjectId(),
            "description": "Demo business",
            "contact": {"phone": "+923001111111"},
            "address": {"city": "Attock", "province": "Punjab"},
            "websiteSettings": {"templateCode": "catalog"},
        }
        category = {"suggestedModules": ["items", "website_builder", "customer_portal", "ai_chat", "payments"]}
        enabled = {"items", "website_builder", "customer_portal", "ai_chat", "payments"}
        formation = {"checks": [{"key": key, "passed": True, "requirement": "List one item"} for key in (
            "business_name", "business_category", "business_description", "contact", "location",
            "website_template", "website_builder", "public_item",
        )]}
        counts = {"sellableItems": 1, "activeItems": 1, "knowledgeDocuments": 1, "paymentSettings": 0, "localPaymentsEnabled": False}

        checks = build_launch_checks(tenant, category, enabled, counts, formation)
        ordering = next(check for check in checks if check["code"] == "ordering_ready")
        self.assertFalse(ordering["completed"])
        self.assertFalse(ordering["required"])

        counts["paymentSettings"] = 1
        counts["localPaymentsEnabled"] = True
        checks = build_launch_checks(tenant, category, enabled, counts, formation)
        ordering = next(check for check in checks if check["code"] == "ordering_ready")
        self.assertTrue(ordering["completed"])

    def test_final_qa_recognizes_phase28_onboarding_metadata(self):
        tenant = {"settings": {"onboarding": {"phase28": {"finalizedAt": "2026-07-02T10:00:00+00:00"}}}}
        self.assertTrue(_phase28_finalized(tenant))
