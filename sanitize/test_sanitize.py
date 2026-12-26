"""Tests for sanitize.py, scan.py patterns and rules loading, using the invented example files."""
import json
import os
import tempfile
import unittest

import sanitize as sz

HERE = os.path.dirname(os.path.abspath(__file__))
RULES = os.path.join(HERE, 'privacy_rules.example.json')


class SanitizeTest(unittest.TestCase):
    def test_example_rules(self):
        with tempfile.TemporaryDirectory() as d:
            manifest, report, excluded = sz.run(RULES, None, d)
            self.assertEqual(len(manifest), 2)
            self.assertEqual(len(excluded), 1)
            texts = {os.path.basename(m[1]): open(m[1], encoding='utf-8').read() for m in manifest}
            stories = texts['001-jane-doe-family-stories.md']
            self.assertNotIn('Jane arrives', stories)
            self.assertNotIn('More detail about the arrival', stories)
            self.assertIn('- Next bullet stays.', stories)
            self.assertIn('The picnic was held on 4 July.', stories)
            self.assertNotIn('held-back-photo-example', stories)
            notes = texts['002-smith-family-notes.md']
            self.assertNotIn('still living', notes)
            self.assertNotIn('Internal file list', notes)
            self.assertTrue(os.path.exists(os.path.join(d, 'sanitize-report.txt')))
            self.assertEqual(json.load(open(os.path.join(d, 'manifest.json'))), manifest)

    def test_originals_untouched(self):
        src = os.path.join(HERE, 'examples', 'smith-family-notes.md')
        before = open(src, encoding='utf-8').read()
        with tempfile.TemporaryDirectory() as d:
            sz.run(RULES, None, d)
        self.assertEqual(open(src, encoding='utf-8').read(), before)


if __name__ == '__main__':
    unittest.main()
