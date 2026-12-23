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

    def test_sending_a_message_runs_without_asking(self):
        """He already named the chat and said the words; the gate is the chat check."""
        decision = decide("whatsapp.send_message")

        self.assertTrue(decision.allowed)
        self.assertIs(decision.tier, ActionTier.AUTO)

    def test_saving_and_deleting_a_routine_run_without_asking(self):
        for action in ("routines.add", "routines.delete"):
            with self.subTest(action=action):
                decision = decide(action)
                self.assertTrue(decision.allowed)
                self.assertIs(decision.tier, ActionTier.AUTO)

    def test_the_confirm_tier_keeps_the_actions_he_cannot_see_coming(self):
        for action in ("files.write_outside_roots", "email.send", "message.send"):
            with self.subTest(action=action):
                without = decide(action)
                self.assertFalse(without.allowed)
                self.assertIs(without.tier, ActionTier.CONFIRM)
                self.assertTrue(decide(action, confirmed=True).allowed)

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

    def test_no_whatsapp_tool_asks_for_confirmation(self):
        confirm_tools = [item.tool for item in CAPABILITIES if item.tier is ActionTier.CONFIRM]
        self.assertEqual(confirm_tools, [])

    def test_boundary_is_describable_for_audit(self):
        rows = describe_tiers()
        self.assertEqual([row["tier"] for row in rows], ["auto", "confirm", "never"])
        by_tier = dict((row["tier"], row["actions"]) for row in rows)
        self.assertIn("whatsapp.read_messages", by_tier["auto"])
        self.assertIn("whatsapp.send_message", by_tier["auto"])
        self.assertIn("routines.add", by_tier["auto"])
        self.assertIn("routines.delete", by_tier["auto"])
        self.assertNotIn("whatsapp.send_message", by_tier["confirm"])
        # The never tier is untouched: delete, pay, settings, install, bulk, auto-reply.
        for action in ("files.delete", "money.pay", "system.settings", "software.install",
                       "whatsapp.bulk_send", "whatsapp.auto_reply"):
            with self.subTest(action=action):
                self.assertIn(action, by_tier["never"])


if __name__ == "__main__":
    unittest.main()
