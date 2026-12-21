import unittest

from jarvis.desktop.capabilities import CAPABILITIES
from jarvis.security.permissions import (
    ACTION_TIERS,
    ActionTier,
    decide,
    describe_tiers,
    tier_for,
)


class PermissionTierTests(unittest.TestCase):
    def test_auto_action_runs_without_confirmation(self):
        decision = decide("whatsapp.open")
        self.assertTrue(decision.allowed)
        self.assertIs(decision.tier, ActionTier.AUTO)

    def test_reading_messages_is_auto(self):
        for action in (
            "whatsapp.read_messages",
            "whatsapp.open_chat",
            "notifications.read",
            "files.read",
        ):
            with self.subTest(action=action):
                self.assertTrue(decide(action).allowed)

    def test_sending_needs_one_confirmation(self):
        without = decide("whatsapp.send_message")
        self.assertFalse(without.allowed)
        self.assertIs(without.tier, ActionTier.CONFIRM)

        with_confirmation = decide("whatsapp.send_message", confirmed=True)
        self.assertTrue(with_confirmation.allowed)

    def test_never_tier_cannot_be_confirmed(self):
        for action in ("files.delete", "money.pay", "system.settings", "software.install"):
            with self.subTest(action=action):
                decision = decide(action, confirmed=True)
                self.assertFalse(decision.allowed)
                self.assertIs(decision.tier, ActionTier.NEVER)

    def test_unregistered_action_defaults_to_never(self):
        self.assertIs(tier_for("whatsapp.delete_everything"), ActionTier.NEVER)
        self.assertFalse(decide("some.unregistered.action", confirmed=True).allowed)

    def test_every_registered_capability_has_a_tier(self):
        for item in CAPABILITIES:
            with self.subTest(tool=item.tool):
                self.assertIn(item.action, ACTION_TIERS)
                self.assertIs(item.tier, ACTION_TIERS[item.action])

    def test_only_sending_is_confirm_among_whatsapp_tools(self):
        confirm_tools = [item.tool for item in CAPABILITIES if item.tier is ActionTier.CONFIRM]
        self.assertEqual(confirm_tools, ["whatsapp_send_message"])

    def test_boundary_is_describable_for_audit(self):
        rows = describe_tiers()
        self.assertEqual([row["tier"] for row in rows], ["auto", "confirm", "never"])
        auto_actions = dict((row["tier"], row["actions"]) for row in rows)["auto"]
        self.assertIn("whatsapp.read_messages", auto_actions)
        self.assertNotIn("whatsapp.send_message", auto_actions)


if __name__ == "__main__":
    unittest.main()
