"""Tests with invented people only."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import apply_updates as au  # noqa: E402

BASE = "".join(x + "\n" for x in [
    "0 HEAD", "1 SOUR Invented", "1 DATE 1 Jan 2000", "2 TIME 10:00:00", "1 CHAR UTF-8",
    "0 @I1@ INDI", "1 NAME Aldo /Quill/", "1 SEX M", "1 FAMS @F1@",
    "1 BIRT", "2 DATE january 5, 1900", "2 PLAC Testville,  Nowhere", "2 SOUR @S1@", "3 PAGE p1",
    "1 RESI", "2 DATE 1920", "2 PLAC Oldtown",
    "0 @I2@ INDI", "1 NAME Brida /Quill/", "1 SEX F", "1 FAMS @F1@", "1 DEAT Y",
    "0 @I3@ INDI", "1 NAME Cato /Quill/", "1 SEX M", "1 FAMC @F1@",
    "1 BIRT", "2 DATE 1925", "1 BAPM", "2 DATE 1925", "1 CHR", "2 DATE 1925",
    "0 @I4@ INDI", "1 NAME Dara /Fenn/", "1 SEX F", "1 NOTE keep me\r",
    "0 @F1@ FAM", "1 HUSB @I1@", "1 WIFE @I2@", "1 CHIL @I3@", "2 _MREL x",
    "1 MARR", "2 DATE 4 Apr 1919", "2 SOUR @S1@",
    "0 @S1@ SOUR", "1 TITL Invented book",
    "0 TRLR",
]).encode()

SECRET = "SECRET-TEXT"


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(self.tmp.cleanup)
        self.rows = []
        self.spec = {"people": [], "facts": [], "marriages": [], "removals": []}
        self.n = 0

    def ts(self):
        self.n += 1
        return "2026-01-01T00:00:%02d" % self.n

    def person(self, pid, op, to, sex="Male", other=None, facts=(), request=True):
        ts = self.ts()
        self.spec["people"].append({"pid": pid, "ts": ts, "op": op, "to_pid": to, "other_parent_pid": other})
        row = {"ts": ts, "pid": to, "op": op, "evidence": SECRET, "note": SECRET,
               "after": {"new_pid": pid, "new_person": {
                   "name": "New%s Vale" % pid, "sex": sex,
                   "facts": [dict({"desc": SECRET, "value": SECRET}, **f) for f in facts]}}}
        if request:
            row["request"] = {"fname": "New%s" % pid, "lname": "Vale", "sufname": ""}
        self.rows.append(row)

    def fact(self, pid, kind, date, place, before=None, **extra):
        ts = self.ts()
        self.spec["facts"].append(dict({"pid": pid, "ts": ts, "type": kind, "date": date, "place": place}, **extra))
        self.rows.append({"ts": ts, "pid": pid, "op": "set-fact", "mode": "edit" if before else "add",
                          "before": dict(type=kind, **before) if before else None,
                          "evidence": SECRET, "confidence": SECRET,
                          "after": {"type": kind, "date": date, "place": place, "desc": SECRET, "value": SECRET}})

    def write(self):
        paths = {k: os.path.join(self.tmp.name, k) for k in ("base", "log", "spec", "out", "report")}
        with open(paths["base"], "wb") as h:
            h.write(BASE)
        with open(paths["log"], "w") as h:
            h.writelines(json.dumps(r) + "\n" for r in self.rows)
        with open(paths["spec"], "w") as h:
            json.dump(self.spec, h)
        return paths

    def run_tool(self):
        paths = self.write()
        with contextlib.redirect_stderr(io.StringIO()):
            code = au.main([x for k, v in paths.items() for x in ("--" + k, v)])
        with open(paths["report"]) as h:
            self.report = json.load(h)
        self.out = None
        if os.path.exists(paths["out"]):
            with open(paths["out"], "rb") as h:
                self.out = h.read()
        return code

    def ok(self):
        self.assertEqual(self.run_tool(), 0, self.report)
        self.ged = au.Gedcom(self.out)
        self.assertEqual(au.problems(self.ged), set())
        return self.ged

    def vals(self, xref, tag):
        return au.values(self.ged.index[xref], tag)

    def ev(self, xref, tag, etype=None):
        return [(e[2], e[3]) for e in au.events(self.ged.index[xref], tag, etype)]


class Links(Case):
    def test_parents_share_one_new_family(self):
        self.person("10", "add-father", "4")
        self.person("11", "add-mother", "4", "Female")
        self.ok()
        fam = self.vals("@I4@", "FAMC")
        self.assertEqual(fam, ["@F2@"])
        self.assertEqual(self.vals("@F2@", "HUSB"), ["@I10@"])
        self.assertEqual(self.vals("@F2@", "WIFE"), ["@I11@"])
        self.assertEqual(self.vals("@I10@", "FAMS"), fam)

    def test_occupied_slot_fails_and_leaves_no_output(self):
        self.person("10", "add-father", "3")
        self.assertEqual(self.run_tool(), 1)
        self.assertIsNone(self.out)
        self.assertEqual(self.report["failed"]["pid"], "3")

    def test_spouse_then_child_with_other_parent(self):
        self.person("10", "add-spouse", "4")
        self.person("11", "add-daughter", "4", "Female", other="10")
        self.ok()
        self.assertEqual(self.vals("@F2@", "HUSB"), ["@I10@"])
        self.assertEqual(self.vals("@F2@", "WIFE"), ["@I4@"])
        self.assertEqual(self.vals("@F2@", "CHIL"), ["@I11@"])

    def test_child_goes_to_family_with_children(self):
        self.person("10", "add-spouse", "1", "Female")
        self.person("11", "add-son", "1")
        self.ok()
        self.assertEqual(self.vals("@I11@", "FAMC"), ["@F1@"])

    def test_child_of_person_without_family(self):
        self.person("10", "add-son", "4")
        self.person("11", "add-daughter", "4", "Female")
        self.ok()
        self.assertEqual(self.vals("@F2@", "CHIL"), ["@I10@", "@I11@"])
        self.assertEqual(self.vals("@F2@", "WIFE"), ["@I4@"])

    def test_ambiguous_child_fails(self):
        self.person("10", "add-spouse", "4")
        self.person("11", "add-spouse", "4")
        self.person("12", "add-son", "4")
        self.assertEqual(self.run_tool(), 1)
        self.assertIsNone(self.out)

    def test_new_person_record_and_name_fallback(self):
        self.person("10", "add-father", "4", request=False, facts=[
            {"type": "Birth", "date": "abt 1870", "place": "Elm"},
            {"type": "Gender", "date": None, "place": None},
            {"type": "Probate", "date": "1900", "place": "Elm"}])
        self.ok()
        text = "".join(self.ged.index["@I10@"])
        self.assertIn("1 NAME New10 /Vale/\n2 GIVN New10\n2 SURN Vale\n1 SEX M\n", text)
        self.assertEqual(self.ev("@I10@", "BIRT"), [("ABT 1870", "Elm")])
        self.assertNotIn("PROB", text)


class Facts(Case):
    def test_add_and_duplicate_add(self):
        self.fact("1", "Residence", "1920", "oldtown")
        self.fact("1", "Arrival", "28 Apr 1890", "Port")
        self.fact("1", "Occupation", "1914-1915", None)
        self.ok()
        self.assertEqual(len(self.ev("@I1@", "RESI")), 1)
        self.assertEqual(self.ev("@I1@", "EVEN", "Arrival"), [("28 APR 1890", "Port")])
        self.assertEqual(self.ev("@I1@", "OCCU"), [("FROM 1914 TO 1915", None)])

    def test_edit_keeps_sources(self):
        self.fact("1", "Birth", "6 Jan 1900", "Newtown",
                  before={"date": "5 Jan 1900", "place": "testville, nowhere"})
        self.ok()
        self.assertEqual(self.ev("@I1@", "BIRT"), [("6 JAN 1900", "Newtown")])
        self.assertIn("2 SOUR @S1@\n3 PAGE p1\n", "".join(self.ged.index["@I1@"]))

    def test_edit_without_match_adds_and_reports(self):
        self.fact("1", "Residence", "1930", "Far", before={"date": "1799", "place": "X"})
        self.ok()
        self.assertEqual(len(self.ev("@I1@", "RESI")), 2)
        self.assertIn("added as new", self.report["notes"][0]["reason"])

    def test_no_second_birth_or_death(self):
        self.fact("1", "Birth", "1901", None)
        self.fact("2", "Death", "3 Mar 1950", "Elm")
        self.fact("3", "Birth", "1926", "Elm", before={"date": "1700", "place": None})
        self.ok()
        self.assertEqual(self.ev("@I1@", "BIRT"), [("1901", "Testville,  Nowhere")])
        self.assertEqual(self.ev("@I2@", "DEAT"), [("3 MAR 1950", "Elm")])
        self.assertEqual(self.ev("@I3@", "BIRT"), [("1926", "Elm")])
        self.assertNotIn(b"DEAT Y", self.out)

    def test_place_override(self):
        self.fact("4", "Residence", "1915", "9 Some Street", place_override="Elm")
        self.ok()
        self.assertEqual(self.ev("@I4@", "RESI"), [("1915", "Elm")])

    def test_no_free_text(self):
        self.person("10", "add-father", "4", facts=[{"type": "Occupation", "date": "1900", "place": "Elm"}])
        self.fact("4", "Death", "1990", "Elm")
        self.ok()
        self.assertNotIn(SECRET.encode(), self.out)

    def test_date_forms(self):
        for raw, want in [
                ("25 Jan 1857", "25 JAN 1857"), ("abt 1853", "ABT 1853"), ("Bef. 3 Aug 1761", "BEF 3 AUG 1761"),
                ("Bet. 28 Oct 1769 and 21 Mar 1770", "BET 28 OCT 1769 AND 21 MAR 1770"),
                ("1914-1915", "FROM 1914 TO 1915"), ("Feb 27, 1890", "27 FEB 1890"), ("Oct 1891", "OCT 1891"),
                ("abt 22 Jun 1815", "ABT 22 JUN 1815"), ("1824", "1824"), (None, None)]:
            self.assertEqual(au.gedcom_date(raw), want)
        for bad in ("sometime", "32 Jan 1900", "1915-1914", "Foo 1900"):
            with self.assertRaises(au.ApplyError):
                au.gedcom_date(bad)

    def test_bad_date_fails(self):
        self.fact("1", "Residence", "spring", "Elm")
        self.assertEqual(self.run_tool(), 1)
        self.assertIsNone(self.out)


class MarriagesAndRemovals(Case):
    def marry(self, a, b, date, place=None, replaces=None):
        self.spec["marriages"].append({"a": a, "b": b, "date": date, "place": place, "replaces_date": replaces})

    def test_replace_date(self):
        self.marry("2", "1", "8 Apr 1919", "Elm", "4 Apr 1919")
        self.ok()
        self.assertEqual(self.ev("@F1@", "MARR"), [("8 APR 1919", "Elm")])
        self.assertIn("2 SOUR @S1@\n", "".join(self.ged.index["@F1@"]))

    def test_create_family(self):
        self.person("10", "add-father", "4")
        self.marry("4", "3", "1950", "Elm")
        self.ok()
        self.assertEqual(self.ev("@F3@", "MARR"), [("1950", "Elm")])
        self.assertEqual(self.vals("@F3@", "HUSB"), ["@I3@"])

    def test_removals(self):
        self.spec["removals"] = [{"kind": "unlink-father", "child": "3", "parent": "1"},
                                 {"kind": "delete-event", "pid": "3", "tags": ["BIRT", "BAPM", "CHR"]}]
        self.ok()
        self.assertEqual(self.vals("@F1@", "CHIL"), [])
        self.assertEqual(self.vals("@I3@", "FAMC"), [])
        self.assertNotIn("1925", "".join(self.ged.index["@I3@"]))
        self.assertNotIn("_MREL", "".join(self.ged.index["@F1@"]))


class Whole(Case):
    def test_untouched_records_identical_and_head(self):
        self.person("10", "add-father", "4")
        self.ok()
        before = au.Gedcom(BASE)
        for xref in ("@I1@", "@I2@", "@I3@", "@F1@", "@S1@"):
            self.assertEqual(self.ged.index[xref], before.index[xref])
        self.assertIn(b"1 NOTE keep me\r\n", self.out)
        head = "".join(self.ged.records[0])
        self.assertEqual(head, "0 HEAD\n1 SOUR Invented\n1 DATE 25 DEC 2026\n2 TIME 10:00:00\n"
                               "1 NOTE %s\n1 CHAR UTF-8\n" % au.HEAD_NOTE)
        self.assertEqual(au.Gedcom(BASE).dump(), BASE)

    def test_deterministic(self):
        self.person("10", "add-father", "4")
        self.fact("10", "Birth", "1870", "Elm")
        self.ok()
        first = self.out
        self.ok()
        self.assertEqual(first, self.out)


if __name__ == "__main__":
    unittest.main()
