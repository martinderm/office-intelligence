"""Tests for Issue #123: cloud-atlas local_derivative OCR on digitally signed PDFs."""

import contextlib
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import convert_cloud_docs as ccd


SIGNED_PDF_BYTES = (
    b"%PDF-1.4\n"
    b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
    b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
    b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\nendobj\n"
    b"4 0 obj\n<< /Type /Sig /ByteRange [0 100 200 50] /Subtype /adbe.pkcs7.detached /Contents <01020304> >>\nendobj\n"
    b"xref\n0 5\n"
    b"0000000000 65535 f \n"
    b"0000000009 00000 n \n"
    b"0000000058 00000 n \n"
    b"0000000115 00000 n \n"
    b"0000000210 00000 n \n"
    b"trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n320\n%%EOF\n"
)


def _fake_ocrmypdf_run(output_bytes=b"%PDF-1.7\n%ocr-output\n"):
    def _runner(cmd, **_kwargs):
        with open(cmd[-1], "wb") as handle:
            handle.write(output_bytes)
        return mock.Mock(returncode=0, stdout=b"", stderr=b"")

    return _runner


def _run_worker(task, **patches):
    parent, child = ccd.multiprocessing.Pipe()
    with contextlib.ExitStack() as stack:
        for name, value in patches.items():
            stack.enter_context(mock.patch.object(ccd, name, value))
        ccd._convert_worker_target(task, child)
    status, payload = parent.recv()
    parent.close()
    return status, payload


class RunOcrSignedDerivativeTests(unittest.TestCase):
    def _run_ocr(self, src_path, dest_abs, redo_ocr=False):
        with mock.patch.object(ccd.shutil, "which", return_value="tool"), \
                mock.patch.object(ccd.subprocess, "run", side_effect=_fake_ocrmypdf_run()) as run_mock:
            ok, msg = ccd.run_ocr_on_pdf(str(src_path), dest_abs=dest_abs, redo_ocr=redo_ocr)
        self.assertTrue(ok, msg)
        self.assertEqual(run_mock.call_count, 1)
        return list(run_mock.call_args.args[0])

    def test_derivative_redo_false_passes_invalidate_digital_signatures(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            src = Path(temp_dir) / "signed.pdf"
            deriv = Path(temp_dir) / "_derivatives" / "signed.pdf"
            src.write_bytes(SIGNED_PDF_BYTES)
            orig_sha = hashlib.sha256(SIGNED_PDF_BYTES).hexdigest()

            cmd = self._run_ocr(src, str(deriv), redo_ocr=False)

            self.assertIn("--invalidate-digital-signatures", cmd)
            self.assertEqual(src.read_bytes(), SIGNED_PDF_BYTES)
            self.assertEqual(hashlib.sha256(src.read_bytes()).hexdigest(), orig_sha)
            self.assertTrue(deriv.is_file())
            self.assertEqual(deriv.read_bytes(), b"%PDF-1.7\n%ocr-output\n")

    def test_derivative_redo_true_passes_invalidate_digital_signatures(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            src = Path(temp_dir) / "signed.pdf"
            deriv = Path(temp_dir) / "_derivatives" / "signed.pdf"
            src.write_bytes(SIGNED_PDF_BYTES)

            cmd = self._run_ocr(src, str(deriv), redo_ocr=True)

            self.assertIn("--invalidate-digital-signatures", cmd)
            self.assertEqual(src.read_bytes(), SIGNED_PDF_BYTES)
            self.assertTrue(deriv.is_file())

    def test_inplace_dest_none_never_passes_invalidate_digital_signatures(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            src = Path(temp_dir) / "source.pdf"
            src.write_bytes(b"%PDF-1.7\n%unsigned\n")

            cmd = self._run_ocr(src, None, redo_ocr=False)

            self.assertNotIn("--invalidate-digital-signatures", cmd)

    def test_inplace_dest_equals_src_never_passes_invalidate_digital_signatures(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            src = Path(temp_dir) / "source.pdf"
            src.write_bytes(b"%PDF-1.7\n%unsigned\n")

            cmd = self._run_ocr(src, str(src), redo_ocr=False)

            self.assertNotIn("--invalidate-digital-signatures", cmd)

    @unittest.skipUnless(os.name == "nt", "Windows case-insensitive path alias")
    def test_inplace_windows_case_alias_never_passes_invalidate_digital_signatures(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            src = Path(temp_dir) / "SignedDoc.pdf"
            src.write_bytes(b"%PDF-1.7\n%unsigned\n")
            alias = src.with_name("signeddoc.pdf")
            self.assertNotEqual(os.path.abspath(str(alias)), os.path.abspath(str(src)))

            cmd = self._run_ocr(src, str(alias), redo_ocr=False)

            self.assertNotIn("--invalidate-digital-signatures", cmd)


class WorkerSignedPdfPolicyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.src = self.root / "cloud" / "signed.pdf"
        self.src.parent.mkdir(parents=True)
        self.src.write_bytes(SIGNED_PDF_BYTES)
        self.src_sha = ccd.calculate_sha256(str(self.src))
        self.assertTrue(ccd.is_digitally_signed_pdf(str(self.src)))

    def tearDown(self):
        self._tmp.cleanup()

    def test_local_derivative_succeeds_on_signed_pdf_with_invalidate_flag(self):
        deriv = self.root / "mirror" / "_derivatives" / "signed.pdf"
        task = {
            "src_abs": str(self.src),
            "src_rel": "data/cloud/X/signed.pdf",
            "src_sha256": self.src_sha,
            "is_doc": False,
            "is_pdf": True,
            "ocr_policy": "local_derivative",
            "redo_ocr": False,
            "derivative_abs": str(deriv),
            "derivative_rel": "memory/cloud/x/_derivatives/signed.pdf",
            "cloud_path_abs": str(self.root / "cloud"),
            "file_timeout": 30,
        }

        with mock.patch.object(ccd.shutil, "which", return_value="tool"), \
                mock.patch.object(ccd.subprocess, "run", side_effect=_fake_ocrmypdf_run()) as run_mock:
            status, payload = _run_worker(
                task,
                convert_to_markdown_raw=lambda _p: "Extracted OCR text\n",
                is_image_based_pdf=lambda *_a, **_k: True,
            )

        self.assertEqual(status, "ok")
        self.assertEqual(payload["ocr_policy"], "local_derivative")
        self.assertEqual(payload["derivative_path"], "memory/cloud/x/_derivatives/signed.pdf")
        self.assertEqual(run_mock.call_count, 1)
        cmd = list(run_mock.call_args.args[0])
        self.assertIn("--invalidate-digital-signatures", cmd)
        self.assertEqual(self.src.read_bytes(), SIGNED_PDF_BYTES)
        self.assertEqual(ccd.calculate_sha256(str(self.src)), self.src_sha)
        self.assertTrue(deriv.is_file())

    def test_enrich_source_aborts_on_signed_pdf_and_never_calls_ocrmypdf(self):
        task = {
            "src_abs": str(self.src),
            "src_rel": "data/cloud/X/signed.pdf",
            "src_sha256": self.src_sha,
            "is_doc": False,
            "is_pdf": True,
            "ocr_policy": "enrich_source",
            "redo_ocr": False,
            "derivative_abs": None,
            "derivative_rel": None,
            "cloud_path_abs": str(self.root / "cloud"),
            "file_timeout": 30,
        }

        with mock.patch.object(ccd.shutil, "which", return_value="tool"), \
                mock.patch.object(ccd.subprocess, "run", side_effect=_fake_ocrmypdf_run()) as run_mock:
            status, payload = _run_worker(
                task,
                convert_to_markdown_raw=lambda _p: "",
                is_image_based_pdf=lambda *_a, **_k: True,
            )

        self.assertEqual(status, "conversion_required")
        self.assertEqual(payload["capability"], "ocr_policy")
        run_mock.assert_not_called()
        self.assertEqual(self.src.read_bytes(), SIGNED_PDF_BYTES)


if __name__ == "__main__":
    unittest.main()
