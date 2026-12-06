"""Release archives are portable snapshots, not copies of the developer checkout."""
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from release_bundle import source_files, archive, checksums, audit, verify_source

class ReleaseBundleTests(unittest.TestCase):
    def test_audit_blocks_secret_patterns_without_echoing_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'fixture.txt'
            secret='ghp_'+'x'*40
            path.write_text(secret,encoding='utf-8')
            with self.assertRaises(ValueError) as error:audit([path])
            self.assertNotIn(secret,str(error.exception))
            self.assertIn('github_token',str(error.exception))
            path.write_text('Authored sample',encoding='utf-8')
            self.assertEqual(audit([path])['highSignalFindings'],0)

    def test_source_members_exclude_history_and_checkout_only_fixtures(self):
        names={p.relative_to(ROOT).as_posix() for p in source_files()}
        for name in ('PRODUCT_LAB.md','docs/legacy-reference.md','evals/card_replay.json','evals/selection_reading_value.json'):
            self.assertNotIn(name,names)
        self.assertIn('scripts/try_sample.py',names)
        self.assertIn('evals/run_journeys.py',names)
        self.assertFalse(any(set(Path(n).parts)&{'.git','.local','__pycache__'} for n in names))

    def test_archives_have_reproducible_bytes_and_verifiable_checksums(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'input';source.mkdir()
            f=source/'sample.txt';f.write_text('Authored sample.',encoding='utf-8')
            out=root/'dist';out.mkdir()
            archive([f],source,out/'first.zip','tide')
            archive([f],source,out/'second.zip','tide')
            self.assertEqual((out/'first.zip').read_bytes(),(out/'second.zip').read_bytes())
            checksums(out)
            for line in (out/'SHA256SUMS').read_text().splitlines():
                expected,name=line.split('  ',1)
                self.assertEqual(expected,hashlib.sha256((out/name).read_bytes()).hexdigest())
            with zipfile.ZipFile(out/'first.zip') as z:self.assertEqual(z.namelist(),['tide/sample.txt'])

    def test_exported_source_has_complete_files_and_documentation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            archive(source_files(),ROOT,root/'source.zip','tide')
            with zipfile.ZipFile(root/'source.zip') as z:z.extractall(root)
            self.assertTrue(verify_source(root/'tide')['localDocumentationLinks'])
            (root/'tide/docs/architecture.md').write_text('[Missing](missing.md)',encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'Broken release documentation'):
                verify_source(root/'tide')
