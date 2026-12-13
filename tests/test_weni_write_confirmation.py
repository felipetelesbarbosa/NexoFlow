"""A06. A sessão HTTP é sintética e a decisão de persistência usa o cliente real."""

import json
import unittest
from unittest.mock import patch

import requests

from weni_client import WeniClient, WeniError
from weni_update import ContactUpdatePlan, GroupAction, _execute_contact_plan


def response(payload, status=200):
    result = requests.Response()
    result.status_code = status
    result.url = "https://example.invalid/contacts"
    result._content = b"" if payload is None else json.dumps(payload).encode()
    return result


def readback(**contact):
    return response({"results": [{"uuid": "u1", **contact}]})


class WriteConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.client = WeniClient("synthetic")
        self.addCleanup(self.client.close)
        self.requests = self.enterContext(patch.object(self.client.session, "request"))
        self.enterContext(patch("weni_client.time.sleep"))
        self.enterContext(patch("weni_client.refresh_network_route"))

    def methods(self):
        for call in self.requests.call_args_list:
            if call.args[0] == "GET":
                self.assertEqual(
                    call.kwargs["params"], {"deleted": "false", "uuid": "u1"}
                )
        return [call.args[0] for call in self.requests.call_args_list]

    def test_timeout_after_commit_never_replays_fields(self):
        self.requests.side_effect = [
            requests.ReadTimeout("sintético"),
            readback(fields={"idade": "30", "pedido_valor": "15.50"}),
        ]
        self.client.update_contact_fields("u1", {"idade": 30, "pedido_valor": 15.5})
        self.assertEqual(self.methods(), ["POST", "GET"])
        self.assertEqual(self.client.metrics_snapshot()["writes_confirmed"], 1)

    def test_group_change_requires_exact_membership_or_confirmed_absence(self):
        for action, groups in (("add", [{"uuid": "g1"}]), ("remove", [])):
            with self.subTest(action=action):
                self.requests.reset_mock()
                self.requests.side_effect = [
                    response(None, 204),
                    readback(groups=groups),
                ]
                self.client.contact_group_action("u1", action=action, group="g1")
                self.assertEqual(self.methods(), ["POST", "GET"])

    def test_retry_only_the_missing_fields_after_fresh_guard_check(self):
        plan = ContactUpdatePlan(
            "u1",
            fields={"idade": 32, "cep": "12345678"},
            previous={"idade": 31, "cep": None},
            guards={"cpf": "123"},
        )
        self.requests.side_effect = [
            response({}),
            readback(fields={"idade": "32", "cep": None, "cpf": "123"}),
            response({"ok": True}),
            readback(fields={**plan.fields, "cpf": "123"}),
        ]
        _execute_contact_plan(self.client, plan)
        self.assertEqual(self.methods(), ["POST", "GET", "POST", "GET"])
        self.assertEqual(
            self.requests.call_args_list[2].kwargs["json"],
            {"fields": {"cep": "12345678"}},
        )
        self.assertEqual(self.client.metrics_snapshot()["writes_requested"], 1)

    def test_two_inconclusive_posts_leave_one_pending_operation(self):
        self.requests.side_effect = [
            response(None),
            readback(groups=[]),
            response(None),
            readback(groups=[]),
        ]
        with self.assertRaises(WeniError):
            self.client.contact_group_action("u1", action="add", group="g1")
        self.assertEqual(self.methods(), ["POST", "GET", "POST", "GET"])
        metrics = self.client.metrics_snapshot()
        self.assertEqual(metrics["writes_requested"], 1)
        self.assertEqual(metrics["writes_pending"], 1)
        self.assertEqual(metrics.get("writes_confirmed", 0), 0)

    def test_changed_source_after_timeout_blocks_retry_and_following_actions(self):
        plan = ContactUpdatePlan(
            "u1",
            fields={"idade": 32},
            previous={"idade": 31},
            guards={"cpf": "123"},
            group_actions=[GroupAction("add", "g1", "LGPD")],
        )
        self.requests.side_effect = [
            requests.ReadTimeout("sintético"),
            readback(fields={"idade": "31", "cpf": "456"}),
        ]
        with self.assertRaises(WeniError):
            _execute_contact_plan(self.client, plan)
        self.assertEqual(self.methods(), ["POST", "GET"])

    def test_ambiguous_reads_cannot_authorize_group_removal_or_repeat(self):
        for payload in (
            {"results": []},
            {"results": [{"uuid": "other", "groups": []}]},
            {"results": [{"uuid": "u1", "groups": []}] * 2},
            {"results": [{"uuid": "u1", "groups": []}], "next": "?page=2"},
            {"results": [{"uuid": "u1"}]},
            {"results": [{"uuid": "u1", "groups": [{"name": "g1"}]}]},
        ):
            with self.subTest(payload=payload):
                self.requests.reset_mock()
                self.requests.side_effect = [response({}), response(payload)]
                with self.assertRaises(WeniError):
                    self.client.contact_group_action("u1", action="remove", group="g1")
                self.assertEqual(self.methods(), ["POST", "GET"])

    def test_single_attempt_never_repeats_and_missing_fields_stay_pending(self):
        self.client.retry_mutations = False
        self.requests.side_effect = [response(None), readback(fields={})]
        with self.assertRaises(WeniError):
            self.client.update_contact_fields("u1", {"idade": 33})
        self.assertEqual(self.methods(), ["POST", "GET"])

    def test_permanent_refusal_not_masked_by_readback(self):
        self.requests.side_effect = [response({}, 403)]
        with self.assertRaises(WeniError) as error:
            self.client.update_contact_fields("u1", {"idade": 33})
        self.assertEqual(error.exception.status_code, 403)
        self.assertEqual(self.methods(), ["POST"])

    def test_no_repeated_post_after_explicit_matching_response(self):
        self.requests.side_effect = [
            response({"uuid": "u1", "fields": {"idade": "30"}})
        ]
        self.client.update_contact_fields("u1", {"idade": 30})
        self.assertEqual(self.methods(), ["POST"])
