"""Somente arquivos temporários e perfis sintéticos, sem chamadas externas."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import weni_dedup
import weni_update as update
from tests.test_runtime_profiles import BOOT, ROOT


def publish(path, uid, *, dedup=True):
    stats = update.UpdateStats()
    plans = [update.ContactUpdatePlan(uid)]
    _, _, digest = update.write_review_snapshot(
        plans, stats, full=False, json_path=path, defer_publication=dedup
    )
    if dedup:
        weni_dedup.write_review(
            path,
            {"pairs": [], "pending": []},
            full=False,
            quarter=None,
            campaign_id="",
            prepared=stats.pending_review,
        )
    return digest


def check_publication_failures():
    # Cada gravação da versão e das cópias, cada retirada de nome anterior
    # e cada troca. Inclusive erro reportado após a ativação do novo JSON.
    for dedup in (True, False):
        for function, count in (
            ("_write_review_file", 7 if dedup else 5),
            ("replace", 5 if dedup else 3),
        ):
            module = os if function == "replace" else update
            original = getattr(module, function)
            for step in range(1, count + 1):
                for after in (False, True):
                    calls = 0

                    def interrupt(*args, original=original, step=step, after=after):
                        nonlocal calls
                        calls += 1
                        if calls != step:
                            return original(*args)
                        if after:
                            original(*args)
                        raise PermissionError("interrupção sintética")

                    with tempfile.TemporaryDirectory() as tmp:
                        path = Path(tmp) / "review.json"
                        publish(path, "anterior", dedup=dedup)
                        with patch.object(module, function, interrupt):
                            try:
                                publish(path, "novo", dedup=dedup)
                            except PermissionError:
                                pass
                            else:
                                raise AssertionError((function, step, after))
                        plans, payload, digest = update.load_review_snapshot(
                            full=False, json_path=path
                        )
                        committed = function == "replace" and step == count and after
                        assert plans[0].contact_uuid == (
                            "novo" if committed else "anterior"
                        )
                        assert payload["segment"] == os.environ["NEXOFLOW_PERFIL"]
                        assert digest == update.verify_review_snapshot(
                            plans, full=False, json_path=path
                        )
                        if dedup:
                            companion = weni_dedup.load_review(
                                path, full=False, quarter=None
                            )
                            assert companion["sha256"] == payload["dedup_sha256"]
                        if os.name != "nt":
                            for item in path.parent.rglob("*"):
                                assert item.stat().st_mode & 0o777 == (
                                    0o700 if item.is_dir() else 0o600
                                )


class ReviewPairTests(unittest.TestCase):
    def test_failures_before_and_after_each_write_and_switch_in_both_profiles(self):
        for profile in ("FARMA", "PET"):
            with self.subTest(profile=profile):
                code = (
                    BOOT
                    + """
from tests.test_weni_review_pair import check_publication_failures
check_publication_failures()
"""
                )
                result = subprocess.run(
                    [sys.executable, "-c", code],
                    cwd=ROOT,
                    env={**os.environ, "NEXOFLOW_PERFIL": profile},
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_crash_between_report_and_json_recovers_previous_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "review.json"
            previous = publish(path, "anterior")
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    BOOT
                    + """
import os, sys
from pathlib import Path
from tests.test_weni_review_pair import publish
path = Path(sys.argv[1])
replace = os.replace
def interrupt(source, destination):
    if destination == path:
        os._exit(77)
    replace(source, destination)
os.replace = interrupt
publish(path, 'novo')
""",
                    str(path),
                ],
                cwd=ROOT,
                timeout=40,
            )
            self.assertEqual(result.returncode, 77)
            _, payload, restored = update.load_review_snapshot(
                full=False, json_path=path
            )
            self.assertEqual(restored, previous)
            self.assertEqual(
                payload["dedup_sha256"],
                weni_dedup.load_review(path, full=False, quarter=None)["sha256"],
            )

    def test_inactive_versions_keep_proven_origin_after_crash_and_replacement(self):
        for profile in ("PET", "FARMA"):
            for dedup in (True, False):
                for after in (True, False):
                    with (
                        self.subTest(profile=profile, dedup=dedup, after=after),
                        tempfile.TemporaryDirectory() as tmp,
                    ):
                        path = Path(tmp) / "review.json"
                        result = subprocess.run(
                            [
                                sys.executable,
                                "-c",
                                BOOT
                                + """
import os, sys
from pathlib import Path
from tests.test_weni_review_pair import publish
path = Path(sys.argv[1])
dedup = sys.argv[2] == "True"
after = sys.argv[3] == "True"
publish(path, 'anterior', dedup=dedup)
replace = os.replace
def interrupt(source, destination):
    if destination == path:
        if after:
            replace(source, destination)
        os._exit(77)
    replace(source, destination)
os.replace = interrupt
publish(path, 'novo', dedup=dedup)
""",
                                str(path),
                                str(dedup),
                                str(after),
                            ],
                            env={**os.environ, "NEXOFLOW_PERFIL": profile},
                            cwd=ROOT,
                            timeout=40,
                        )
                        self.assertEqual(result.returncode, 77)
                        before = update.inventory_review_versions(path)
                        self.assertEqual(before["recuperacao_pendente"], 1)
                        self.assertEqual(before["sem_classificacao"], 1)
                        payload, _ = update._read_review(path)
                        self.assertEqual(payload["segment"], profile)
                        expected = "substituida" if after else "preparo_interrompido"
                        for _ in range(3):
                            counts = update.inventory_review_versions(path)
                            self.assertEqual(counts["ativa"], 1)
                            self.assertEqual(counts[expected], 1)
                            self.assertEqual(sum(counts.values()), 2)
                            publish(path, "atual", dedup=dedup)
                        self.assertEqual(update.inventory_review_versions(path), counts)
                        (marker,) = path.parent.glob(".weni-*/.retencao")
                        marker.write_bytes(b"ilegivel")
                        self.assertEqual(
                            update.inventory_review_versions(path)["sem_classificacao"],
                            1,
                        )
                        self.assertTrue(marker.exists())

    def test_divergence_blocks_before_dedup_and_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "review.json"
            publish(path, "sintetico")
            folder = update._review_directory(
                path, json.loads(path.read_bytes())["review_version"]
            )
            report = path.with_suffix(".txt")
            for file in (path, report, weni_dedup.companion(path)):
                for target in (file, folder / file.name):
                    with self.subTest(file=target):
                        original = target.read_bytes()
                        target.write_bytes(original + b" ")
                        with self.assertRaises(update.PlanAuditError):
                            update.verify_review_snapshot(
                                [update.ContactUpdatePlan("sintetico")],
                                full=False,
                                json_path=path,
                            )
                        with (
                            patch.object(
                                weni_dedup, "DIRECTORY", path.parent / "dedup"
                            ),
                            patch.object(weni_dedup, "WeniClient") as client,
                            self.assertRaises(update.PlanAuditError),
                        ):
                            weni_dedup.run_with_dedup(
                                apply=True,
                                full=False,
                                quarter=None,
                                review_path=path,
                                update=Mock(side_effect=AssertionError),
                            )
                        client.assert_not_called()
                        target.write_bytes(original)

    def test_archived_delivery_keeps_its_own_private_version(self):
        from run_delivery_tickets import _archive_delivery_review

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "delivery.json"
            original = publish(path, "anterior", dedup=False)
            archive = _archive_delivery_review(path)
            publish(path, "novo", dedup=False)
            _, _, digest = update.load_review_snapshot(
                full=False, json_path=archive / path.name
            )
            self.assertEqual(original, digest)
            self.assertEqual(
                update.inventory_review_versions(archive / path.name)["arquivada"], 1
            )

    @unittest.skipUnless(os.name == "nt", "DACL do Windows")
    def test_windows_private_dacl_before_and_after_activation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "review.json"
            original = os.replace
            checked = False

            def inspect_files():
                subprocess.run(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-NonInteractive",
                        "-Command",
                        """
$ErrorActionPreference = 'Stop'
$files = @(Get-ChildItem -Force -File -Recurse | Where-Object { $_.Extension -in ".json",".txt" })
if ($files.Count -ne 6) { exit 1 }
foreach ($file in $files) {
  $acl = [System.IO.File]::GetAccessControl($file.FullName)
  $rules = @($acl.GetAccessRules($true,$true,[System.Security.Principal.SecurityIdentifier]))
  if (!$acl.AreAccessRulesProtected -or $rules.Count -ne 1) { exit 2 }
  if ($rules[0].IdentityReference.Value -ne 'S-1-3-4') { exit 3 }
  $stream = [System.IO.File]::OpenRead($file.FullName)
  $stream.Dispose()
}
""",
                    ],
                    cwd=tmp,
                    check=True,
                    timeout=30,
                )

            def check_pending(source, destination):
                nonlocal checked
                if not checked:
                    checked = True
                    inspect_files()
                original(source, destination)

            with patch.object(os, "replace", check_pending):
                publish(path, "sintetico")
            self.assertTrue(checked)
            inspect_files()

    def test_parallel_reader_does_not_undo_a_live_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "review.json"
            expected = publish(path, "anterior")
            with update._review_lock(path), self.assertRaises(update.PlanAuditError):
                update.load_review_snapshot(full=False, json_path=path)
            _, _, digest = update.load_review_snapshot(full=False, json_path=path)
            self.assertEqual(digest, expected)

    def test_unverified_legacy_pair_requires_new_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "review.json"
            publish(path, "anterior")
            payload = json.loads(path.read_bytes())
            payload.pop("review_version")
            payload.pop("report_sha256")
            payload["schema_version"] = 6
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(update.PlanAuditError, "dry-run"):
                update.load_review_snapshot(full=False, json_path=path)
