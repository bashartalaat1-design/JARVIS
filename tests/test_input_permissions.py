import unittest

from jarvis.screen.input import INPUT_ACTIONS, TOOL_ACTIONS
from jarvis.security.permissions import (
    ACTION_TIERS,
    ActionTier,
    decide,
    describe_tiers,
    tier_for,
)


class InputPermissionTests(unittest.TestCase):
    def test_every_input_action_is_registered_and_auto(self):
        for action in INPUT_ACTIONS:
            with self.subTest(action=action):
                self.assertIn(action, ACTION_TIERS)
                self.assertIs(tier_for(action), ActionTier.AUTO)

    def test_typing_and_clicking_run_without_confirmation(self):
        for action in INPUT_ACTIONS:
            with self.subTest(action=action):
                decision = decide(action)
                self.assertTrue(decision.allowed)
                self.assertIs(decision.tier, ActionTier.AUTO)
                self.assertTrue(decide(action, confirmed=False).allowed)

    def test_no_input_action_needs_a_prompt(self):
        rows = describe_tiers()
        confirm = dict((row["tier"], row["actions"]) for row in rows)["confirm"]
        for action in INPUT_ACTIONS:
            with self.subTest(action=action):
                self.assertNotIn(action, confirm)

    def test_the_two_blocked_contexts_are_never(self):
        for action in ("input.secure_desktop", "input.password_field"):
            with self.subTest(action=action):
                decision = decide(action, confirmed=True)
                self.assertFalse(decision.allowed)
                self.assertIs(decision.tier, ActionTier.NEVER)

    def test_the_old_never_tier_is_unchanged(self):
        for action in ("files.delete", "money.pay", "system.settings", "software.install"):
            with self.subTest(action=action):
                decision = decide(action, confirmed=True)
                self.assertFalse(decision.allowed)
                self.assertIs(decision.tier, ActionTier.NEVER)

    def test_every_chat_input_tool_maps_to_a_registered_action(self):
        for tool, action in TOOL_ACTIONS.items():
            with self.subTest(tool=tool):
                self.assertIn(action, ACTION_TIERS)
                self.assertIs(tier_for(action), ActionTier.AUTO)

    def test_input_actions_show_up_in_the_audit_view(self):
        rows = {row["tier"]: row["actions"] for row in describe_tiers()}
        self.assertIn("input.type", rows["auto"])
        self.assertIn("input.click", rows["auto"])
        self.assertIn("input.password_field", rows["never"])
        self.assertIn("input.secure_desktop", rows["never"])


if __name__ == "__main__":
    unittest.main()
