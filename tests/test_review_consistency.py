"""Exercita o contrato do verificador antes da etapa de empacotamento."""

import unittest
from unittest.mock import patch

import auditar_consistencia as audit


class ReviewConsistency(unittest.TestCase):
    def test_review_format_and_protections_must_match_the_installer(self):
        original = audit.read
        for required in (
            "",
            "REVIEW_SCHEMA_VERSION = 7",
            "_protect_review_file",
            "_publish_locked_review",
            "_recover_review",
            '"report_sha256"',
            '"review_version"',
        ):
            with self.subTest(required=required):

                def read(name, removed=required):
                    content = original(name)
                    if name == "app/weni_update.py" and removed:
                        return content.replace(removed, "desatualizado")
                    return content

                with (
                    patch.object(audit, "read", read),
                    patch.object(audit, "ok"),
                    patch.object(audit, "fail") as fail,
                ):
                    audit.check_weni_update_safety()
                if required:
                    fail.assert_called_once()
                else:
                    fail.assert_not_called()
