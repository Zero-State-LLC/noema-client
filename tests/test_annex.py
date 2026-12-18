import unittest

from noema_client.actions import validate_proposal
from noema_client.errors import NoemaActionRejected
from noema_client.observations import to_observation
from noema_client.policy import ClientPolicy
from noema_client.types import ActionProposal


class SiteTest(unittest.TestCase):
    def test_only_exact_opt_in_site_proposals(self):
        for op in ("SURVEY_SITE", "EXTEND"):
            offer = dict(action="BUILD", verb="BUILD", operation=op, target_id="site.a", available=True)
            obs = to_observation({"affordances": [offer]})
            policy = ClientPolicy(allowed_actions=[op])
            proposal = ActionProposal(op, "site.a")
            result = validate_proposal(proposal, obs, policy)
            self.assertEqual(result.command, "BUILD")
            self.assertEqual(result.arguments, {"operation": op, "entity_id": "site.a"})
            for rows in ([], [offer, offer], [dict(offer, available=False)], [dict(offer, acting_for="org")],
                         [dict(offer, verb="MOVE")], [dict(offer, target_id="site.b")]):
                with self.assertRaises(NoemaActionRejected):
                    validate_proposal(proposal, to_observation({"affordances": rows}), policy)
            for wrong in (ActionProposal(op), ActionProposal(op, "site.a", {"line": "override"}),
                          ActionProposal("BUILD", "site.a", {"operation": op})):
                with self.assertRaises(NoemaActionRejected):
                    validate_proposal(wrong, obs, policy)
            for denied in (ClientPolicy(), ClientPolicy(allowed_actions=[op], denied_actions=["BUILD"])):
                with self.assertRaises(NoemaActionRejected):
                    validate_proposal(proposal, obs, denied)
