#!/usr/bin/env python3
"""Tests for ged_audit.py against a tiny synthetic GEDCOM. Run: python3 -m unittest test_ged_audit -v"""
import os
import tempfile
import unittest

import ged_audit as ga

GED = """0 HEAD
1 CHAR UTF-8
0 @S1@ SOUR
1 TITL Ancestry Family Trees
0 @S2@ SOUR
1 TITL 1900 United States Federal Census
0 @I1@ INDI
1 NAME Jane /Doe/
1 SEX M
1 BIRT
2 DATE 9 Jul 1970
2 PLAC Springfield, Sangamon, Illinois, USA
1 SOUR @S2@
2 _APID 1,7602::111
1 NOTE First part
2 CONC  continued
2 CONT second line
1 FAMC @F1@
1 FAMS @F4@
0 @I2@ INDI
1 NAME Peter /Doe/
1 SEX M
1 BIRT
2 DATE abt 1940
2 PLAC 1676890, Suffolk, England
1 DEAT
2 DATE 1930
1 FAMC @F2@
1 FAMS @F1@
0 @I3@ INDI
1 NAME Mary /Dugan/
1 SEX F
1 BIRT
2 DATE 1920
1 SOUR @S1@
1 FAMS @F1@
0 @I4@ INDI
1 NAME David /Doe/
1 SEX M
1 BIRT
2 DATE 1910
1 FAMS @F2@
0 @I5@ INDI
1 NAME Mark /Doe/
1 SEX M
1 BIRT
2 DATE 1977
1 FAMC @F1@
0 @I6@ INDI
1 NAME Daniel /Doe/
1 SEX M
1 BIRT
2 DATE 1938
1 FAMC @F2@
1 FAMS @F3@
0 @I7@ INDI
1 NAME Kevin /Doe/
1 SEX M
1 BIRT
2 DATE 1970
1 FAMC @F3@
1 FAMS @F5@
0 @I8@ INDI
1 NAME Joan /Roe/
1 SEX F
1 FAMC @F6@
1 FAMS @F4@
0 @I9@ INDI
1 NAME Martin /Roe/
1 SEX M
1 FAMS @F6@
0 @I10@ INDI
1 NAME Ruth /Kelly/
1 SEX F
1 FAMS @F5@
0 @I11@ INDI
1 NAME Mark /Doe/
1 SEX M
1 BIRT
2 DATE 1978
1 FAMC @F1@
0 @F1@ FAM
1 HUSB @I2@
1 WIFE @I3@
1 CHIL @I1@
1 CHIL @I5@
1 CHIL @I11@
0 @F2@ FAM
1 HUSB @I4@
1 CHIL @I2@
1 CHIL @I6@
0 @F3@ FAM
1 HUSB @I6@
1 CHIL @I7@
0 @F4@ FAM
1 HUSB @I1@
1 WIFE @I8@
1 MARR
2 DATE 1999
2 PLAC Boston, Massachusetts, USA
0 @F5@ FAM
1 HUSB @I7@
1 WIFE @I10@
0 @F6@ FAM
1 HUSB @I9@
1 CHIL @I8@
0 TRLR
"""


class AuditTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = ga.parse_gedcom(GED)
        cls.tree = ga.Tree(cls.records)
        cls.rels = ga.compute_relationships(cls.tree, '@I1@')
        cls.living = ga.compute_flags(cls.tree, ga.estimate_birth_years(cls.tree))
        cls.P = cls.tree.people

    # parsing
    def test_parse_counts_and_names(self):
        self.assertEqual(len(self.P), 11)
        self.assertEqual(len(self.tree.fams), 6)
        self.assertEqual(self.P['@I1@'].name, 'Jane Doe')
        self.assertEqual(self.P['@I1@'].surname, 'Doe')
        self.assertEqual(self.tree.source_title('@S2@'), '1900 United States Federal Census')

    def test_conc_cont(self):
        indi = next(r for r in self.records if r.xref == '@I1@')
        self.assertEqual(indi.val('NOTE'), 'First part continued\nsecond line')

    def test_citations_and_apids(self):
        p = self.P['@I1@']
        self.assertEqual(len(p.cites), 1)
        self.assertEqual(p.apids, {'1,7602::111'})

    def test_parse_year(self):
        self.assertEqual(ga.parse_year('abt 1940'), (1940, True))
        self.assertEqual(ga.parse_year('july 9, 1975'), (1975, False))
        self.assertEqual(ga.parse_year('11/23/1850')[0], 1850)
        self.assertEqual(ga.parse_year('24 September 0768')[0], 768)

    # relationship labels
    def test_relationship_labels(self):
        r = {x: v['label'] for x, v in self.rels.items()}
        self.assertEqual(r['@I1@'], 'self')
        self.assertEqual(r['@I2@'], 'father')
        self.assertEqual(r['@I4@'], 'grandfather')
        self.assertEqual(r['@I5@'], 'brother')
        self.assertEqual(r['@I6@'], 'uncle')
        self.assertEqual(r['@I7@'], '1st cousin')
        self.assertEqual(r['@I10@'], 'spouse of 1st cousin')
        self.assertEqual(r['@I8@'], 'wife')
        self.assertEqual(r['@I9@'], "wife's father")

    def test_kin_terms(self):
        self.assertEqual(ga.kin_term(5, 0, 'M'), '3rd great-grandfather')
        self.assertEqual(ga.kin_term(3, 0, 'F'), 'great-grandmother')
        self.assertEqual(ga.kin_term(3, 2, 'M'), '1st cousin once removed')
        self.assertEqual(ga.kin_term(4, 4, 'F'), '3rd cousin')
        self.assertEqual(ga.kin_term(3, 1, 'M'), 'great-uncle')
        self.assertEqual(ga.kin_term(4, 1, 'F'), '2nd great-aunt')
        self.assertEqual(ga.kin_term(1, 3, 'M'), 'great-nephew')
        self.assertEqual(ga.kin_term(0, 2, 'F'), 'granddaughter')

    def test_lines(self):
        self.assertTrue(self.rels['@I2@']['direct'])
        self.assertEqual(self.rels['@I4@']['line'], "father's side")
        self.assertEqual(self.rels['@I3@']['line'], "mother's side")
        self.assertEqual(self.rels['@I5@']['line'], 'both parents')
        self.assertEqual(self.rels['@I9@']['line'], 'spouse side')

    # flags
    def test_flag_death_before_birth(self):
        self.assertIn('death_before_birth', self.P['@I2@'].codes())

    def test_flag_mother_over_50_and_born_after_father_death(self):
        # mother Mary 1920 -> Michael 1977 is mother aged 57; father Patrick "died" 1930
        self.assertIn('mother_over_50', self.P['@I5@'].codes())
        self.assertIn('born_after_father_death', self.P['@I5@'].codes())
        self.assertNotIn('parent_born_after_child', self.P['@I1@'].codes())

    def test_flag_numeric_place(self):
        self.assertIn('place_numeric_id', self.P['@I2@'].codes())

    def test_flag_sources(self):
        self.assertIn('tree_only_sources', self.P['@I3@'].codes())
        self.assertIn('no_sources', self.P['@I4@'].codes())
        self.assertNotIn('no_sources', self.P['@I1@'].codes())

    def test_flag_duplicate(self):
        self.assertIn('possible_duplicate', self.P['@I5@'].codes())
        self.assertIn('possible_duplicate', self.P['@I11@'].codes())

    def test_living_and_end_of_line(self):
        self.assertIn('@I1@', self.living)
        self.assertNotIn('missing_death_date', self.P['@I1@'].codes())
        self.assertIn('end_of_line', self.P['@I4@'].codes())
        self.assertIn('missing_mother', self.P['@I2@'].codes())
        self.assertIn('missing_marriage_date', self.P['@I7@'].codes())

    def test_run_writes_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            ged = os.path.join(d, 'in.ged')
            with open(ged, 'w', encoding='utf-8') as fh:
                fh.write(GED)
            out = os.path.join(d, 'out')
            ga.run(ged, out, 'Jane Doe')
            for f in ('people.csv', 'queue.md', 'summary.md'):
                self.assertTrue(os.path.getsize(os.path.join(out, f)) > 0)


if __name__ == '__main__':
    unittest.main()
