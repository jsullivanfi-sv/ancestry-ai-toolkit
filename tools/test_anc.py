"""Offline tests for anc.py parsers and payload builders (no browser, no network).

Fixtures are small hand-built copies of the markup/JSON observed live on 2026-11-01.
Run: python3 -m unittest test_anc -v
"""
import base64
import json
import os
import sys
import tempfile
import unittest
import zlib
from unittest import mock

os.environ.setdefault("ANC_TREE_ID", "000000000")
import anc

PERSON_DATA = {
    "personId": "100000000002", "treeId": "000000000", "userId": "u-1",
    "person": {
        "PersonCard": {"FullName": "Marguerite ALBERT", "Given": "Marguerite", "Surname": "ALBERT",
                       "IsLiving": False, "MediaItemsCount": 0, "GalleryCount": 0, "HintsCount": 5,
                       "Notes": None, "CommentCount": 0},
        "PersonResearch": {
            "PersonFacts": [
                {"TypeString": "Gender", "Value": "Female", "AssertionId": "100000000014",
                 "SourceCitationIDs": "100000000013", "SourceCitationCount": 1, "CanEdit": True},
                {"TypeString": "Marriage", "Date": "28 JAN 1828", "AssertionId": "100000000017", "CanEdit": True,
                 "FactTargetPerson": {"Id": 100000000001, "FullName": "Charles DOIRON"}},
                {"TypeString": "Family Event", "Date": "29 NOV 1828", "AssertionId": "100000000016",
                 "Description": "Her son Eug&#232;ne was born", "CanEdit": False},
                {"TypeString": "BbogDismissal", "AssertionId": None},
                {"TypeString": "Death", "Date": "07 JUL 1876", "Place": "Caraquet, 1653966, New Brunswick, Canada",
                 "AssertionId": "100000000015", "SourceCitationIDs": "100000000012 100000000013",
                 "SourceCitationCount": 2, "CanEdit": True,
                 "PlaceGpids": {"CityId": 1653990, "CountyId": 1653966, "StateId": 5004, "CountryId": 3243}},
            ],
            "PersonSources": [{"Title": "1871 Census of Canada", "CitationId": "1",
                               "ViewRecordUrl": "/search/collections/1578/records/1344563?tid=000000000",
                               "RecordId": "1344563", "DatabaseId": "1578", "AssertionIds": "100000000015",
                               "Detail": "Year: 1871", "SourceType": 0}],
            "UGCPersonSources": [],
            "PersonFamily": {
                "Fathers": [{"Id": 100000000005, "FullName": "Jean Baptiste Albert", "LifeRange": "1760&ndash;1830"}],
                "Mothers": [{"Id": 100000000006, "FullName": "Therese Lanteigne", "LifeRange": "1757&ndash;1849"}],
                "Spouses": [{"Id": 100000000001, "FullName": "Charles DOIRON"}],
                "Children": [[{"Id": 100000000003, "FullName": "Eugène DOIRON"},
                              {"Id": 100000000004, "FullName": "Marie DOIRON"}]],
                "Siblings": [],
            },
        },
    },
}

HINTS_HTML = """
<div id="hintsRegion">
<section class="hintCard con" data-hintid="1000000000004" data-treeid="000000000" data-personid="100000000002"
  data-hinttype="4" data-dbid="61511" data-objectid="90125958" data-hasaccess="true">
 <h2 class="hintTitle"><a class="bold hintViewDetails" href="/search/collections/61511/records/90125958?tid=000000000&amp;hid=1000000000004">
   New Brunswick, Canada, Marriages, 1789-1950 </a></h2>
 <div class="hintCategory">Birth, Marriage &amp; Death</div>
 <table><tbody>
  <tr class="quickCompareRow"><th class="hintKey">Name</th><td class="hintRecordData">
    <span class="hintRecordValue">Margaret</span> <span class="hintRecordValue">Albert</span></td>
    <td class="hintStatus"></td><td class="hintTreeData">Marguerite ALBERT</td></tr>
  <tr class="quickCompareRow"><th class="hintKey">Marriage</th><td class="hintRecordData">
    <span class="hintRecordValue">28 Jan 1828</span><span class="hintRecordValue">Saumarez, Gloucester</span></td>
    <td class="hintStatus"><strong class="hintStatusText">New</strong></td><td class="hintTreeData">-</td></tr>
 </tbody></table>
</section>
<section class="hintCard con memberTreeHint" data-hinttype="2" data-hintid="1000000000005"
  data-sourcegid="100000000011:1030:700000002">
 <a class="singleMemberTreeHintTitle hintViewDetails" href="/family-tree/person/tree/700000002/person/100000000011/facts">Marguerite Albert</a>
 <span class="treeName"><h2>Hebert/Doucet Family Tree</h2></span>
</section>
</div>"""

SEARCH_HTML = """<ol>
<li id="resultItem-0" class="conSection searchResultRow global" data-view="desktopResult"><div>
 <a class="calloutTriggerNoArrow global-results-title-link" data-title-link-type="record"
   href="/search/collections/7884/records/11220793?tid=&amp;pid=#?_phcmd=u('x')"><span>1910 United States Federal Census</span></a>
 <div class="resultCategory">1910s</div>
 <a href="/imageviewer/collections/7884/images/31111_4330085-00406?pid=11220793#x" class="view-image-thumbnail">View</a>
 <span class="badge searchBadge">Seen today</span>
 <table><tbody class="result-fields"><tr><th scope="row">Name</th><td><span class="bold">John</span> Doe</td></tr>
 <tr><th scope="row">Birth</th><td>1883 Ireland</td></tr></tbody></table></div></li>
<li id="resultItem-0" class="conSection searchResultRow global"><a class="global-results-title-link" href="/x">dup</a></li>
<li id="resultItem-1" class="conSection searchResultRow global" data-view="desktopResult">
 <a class="global-results-title-link" data-title-link-type="image" href="/mediaui-viewer/collection/1030/tree/1/person/2/media/abc">
 Public Member Photos</a><span class="icon iconLock"></span></li>
</ol>"""

RECORD_HTML = """<html><head><title>1910 United States Federal Census - Ancestry.com</title></head><body>
<h1>John Doe</h1>
<a href="/imageviewer/collections/7884/images/31111_4330085-00406?pid=11220793&amp;usePUB=true">View</a>
<div id="recordFieldsContainer"><dl class="table">
 <dt>Name</dt><dd data-field-name="SelfName"><span class="srchHit">John Doe
   <span class="altValue">[William Doe]</span></span></dd>
 <dt>Birth Date</dt><dd data-field-name="SelfBirthDate"> 1883 </dd>
</dl></div>
<table class="table tableHorizontal tableHorizontalRuled"><tr><th>Household Members (Name)</th><th>Age</th></tr>
 <tr><td>John Mulcahy</td><td>35</td></tr><tr><td>John Doe</td><td>27</td></tr></table>
<section id="sourceCitation"><section class="conSecond"><header class="conHeader"><h3 class="citationTitle">Citation</h3></header>
 <div class="conBody sourceText"><p>Year: <em>1910</em>; Roll: <em>T624_604</em></p></div></section></section>
</body></html>"""

FACTEDIT = {"html": '<div><script>window.getFactEditData = ' + json.dumps({
    "name": "Marguerite ALBERT", "givenName": "Marguerite", "surname": "ALBERT", "gender": "Female",
    "hasBirthEvent": True, "hasDeathEvent": True, "type": "Death", "date": "07 JUL 1876",
    "place": "Caraquet, 1653966, New Brunswick, Canada", "GPID": "1653990,1653966,5004,3243",
    "eventType": {"type": "Death", "isDeath": True, "isRelationship": False},
    "title": "Death", "showMap": False, "showOnLifeStory": True, "canEdit": True, "assertionId": "100000000015",
    "mode": "edit", "saveAssertionUrl": "https://www.ancestry.com/x/assertion/100000000015/save",
    "newEventOptionsList": {"commonFactsList": [{"key": "event_birth", "value": "Birth"}],
                            "otherFactsList": [{"key": "event_burial", "value": "Burial"},
                                               {"key": "event_cause_of_death", "value": "Cause of Death"}]},
}) + ';</script></div>'}


class TestDom(unittest.TestCase):
    def test_parse_and_find(self):
        r = anc.parse_html('<div class="a b"><p id="x">Hi <b>there</b><br>you</p><img src=y></div>')
        self.assertEqual(r.find(id="x").text(), "Hi there you")
        self.assertEqual(r.find(tag="div").classes, ["a", "b"])
        self.assertIsNotNone(r.find(tag="img"))

    def test_unclosed_tags_do_not_swallow_siblings(self):
        r = anc.parse_html("<ul><li>one<li>two</ul><p>after</p>")
        self.assertEqual(r.find(tag="p").text(), "after")


class TestPerson(unittest.TestCase):
    def test_extract_person_data(self):
        page = ('<html><script id="person-data" type="application/json">' + json.dumps(PERSON_DATA)
                + "</script></html>")
        self.assertEqual(anc.extract_person_data(page)["personId"], "100000000002")
        with self.assertRaises(anc.AncError):
            anc.extract_person_data("<html>signed out</html>")

    def test_summarize(self):
        p = anc.summarize_person(PERSON_DATA)
        self.assertEqual(p["name"], "Marguerite ALBERT")
        self.assertEqual(p["sex"], "Female")
        self.assertEqual([f["type"] for f in p["facts"]], ["Gender", "Marriage", "Death"])
        death = p["facts"][2]
        self.assertEqual(death["fact_id"], "100000000015")
        self.assertEqual(death["citation_ids"], ["100000000012", "100000000013"])
        self.assertEqual(p["facts"][1]["with"], {"pid": "100000000001", "name": "Charles DOIRON"})
        self.assertEqual(p["family_event_rows_hidden"], 1)
        self.assertEqual([x["rel"] for x in p["parents"]], ["father", "mother"])
        self.assertEqual(p["parents"][0]["life"], "1760–1830")
        self.assertEqual([c["pid"] for c in p["children"]], ["100000000003", "100000000004"])
        self.assertEqual(p["sources"][0]["record_url"],
                         "https://www.ancestry.com/search/collections/1578/records/1344563?tid=000000000")
        self.assertEqual(p["sources"][0]["kind"], "record")


class TestHintsSearchRecord(unittest.TestCase):
    def test_hints(self):
        hs = anc.parse_hints_html(HINTS_HTML)
        self.assertEqual(len(hs), 2)
        r = hs[0]
        self.assertEqual((r["hint_id"], r["kind"], r["collection_id"], r["record_id"]),
                         ("1000000000004", "record", "61511", "90125958"))
        self.assertEqual(r["title"], "New Brunswick, Canada, Marriages, 1789-1950")
        self.assertEqual(r["category"], "Birth, Marriage & Death")
        self.assertTrue(r["url"].endswith("hid=1000000000004"))
        self.assertEqual(r["fields"][1], {"field": "Marriage", "record": ["28 Jan 1828", "Saumarez, Gloucester"],
                                          "tree": "-", "status": "New"})
        t = hs[1]
        self.assertEqual((t["kind"], t["tree_name"], t["person_name"]),
                         ("tree", "Hebert/Doucet Family Tree", "Marguerite Albert"))

    def test_hint_record_json_drops_tokens(self):
        j = {"Gid": {"Value": "936018:1110:936018"}, "ImageIds": ["d13p_31340888"],
             "Fields": [{"Label": "Name", "FieldName": "SelfName", "Value": "Margaret Albert"},
                        {"Label": "Spouse", "FieldName": "Spouse", "Value": "Charles Doiron",
                         "Url": "/search/collections/1110/records/700000003"}],
             "Features": [{"FeatureName": "ContentRights", "SubscriptionAccessToken": "0",
                           "HasRecordViewRights": True, "HasImageViewRights": False}]}
        r = anc.parse_hint_record_json(j)
        self.assertEqual(r["fields"][1]["url"], "https://www.ancestry.com/search/collections/1110/records/700000003")
        self.assertEqual((r["can_view_record"], r["can_view_image"]), (True, False))
        self.assertNotIn("Token", json.dumps(r))

    def test_search_url(self):
        u = anc.build_search_url({"first": "John", "last": "Doe", "birth_year": 1883,
                                  "birth_place": "Ireland", "residence_place": "Massachusetts", "count": 5})
        self.assertEqual(u, "https://www.ancestry.com/search/?name=John_Doe&birth=1883_Ireland"
                            "&residence=_Massachusetts&count=5")
        self.assertIn("/search/collections/7884/?", anc.build_search_url({"collection": 7884, "keyword": "x"}))

    def test_search_rows(self):
        rows = anc.parse_search_html(SEARCH_HTML)
        self.assertEqual(len(rows), 2)  # mobile duplicate dropped
        r = rows[0]
        self.assertEqual((r["title"], r["collection_id"], r["record_id"], r["category"]),
                         ("1910 United States Federal Census", "7884", "11220793", "1910s"))
        self.assertNotIn("#", r["url"])
        self.assertEqual(r["fields"], {"Name": "John Doe", "Birth": "1883 Ireland"})
        self.assertFalse(r["locked"])
        self.assertTrue(rows[1]["locked"])
        self.assertIsNone(rows[1]["record_id"])

    def test_record(self):
        r = anc.parse_record_html(RECORD_HTML)
        self.assertEqual(r["title"], "1910 United States Federal Census")
        self.assertEqual(r["fields"][0], {"label": "Name", "field": "SelfName", "value": "John Doe",
                                          "alternates": ["William Doe"]})
        self.assertEqual(r["fields"][1]["value"], "1883")
        self.assertEqual(r["household"], [{"Household Members (Name)": "John Mulcahy", "Age": "35"},
                                          {"Household Members (Name)": "John Doe", "Age": "27"}])
        self.assertEqual(r["citation"], "Year: 1910 ; Roll: T624_604")
        self.assertEqual(r["image_id"], "31111_4330085-00406")
        self.assertFalse(r["locked"])

    def test_record_locked(self):
        r = anc.parse_record_html("<html><title>X</title><body>Upgrade to see this record</body></html>")
        self.assertTrue(r["locked"])


class TestFactPayload(unittest.TestCase):
    def setUp(self):
        self.data = anc.parse_factedit(FACTEDIT)

    def test_parse_factedit(self):
        self.assertEqual(self.data["assertionId"], "100000000015")

    def test_place_only_edit_keeps_date_and_uses_suggestion(self):
        match = {"placeName": "Caraquet, Gloucester, New Brunswick, Canada", "GPID": "1653990,1653966,5004,3243"}
        p = anc.build_fact_payload(self.data, place=match["placeName"], place_match=match)
        self.assertEqual(p["date"], "07 JUL 1876")
        self.assertEqual(p["location"], match)
        self.assertEqual(p["eventType"], "Death")
        self.assertEqual(p["name"], {"givenName": "Marguerite", "surname": "ALBERT", "suffix": ""})
        self.assertEqual(p["description"], "")

    def test_unmatched_place_is_plain_text(self):
        p = anc.build_fact_payload(self.data, place="Somewhere new")
        self.assertEqual(p["location"], "Somewhere new")

    def test_revert_payload_is_original(self):
        p = anc.build_fact_payload(self.data)
        self.assertEqual(p["location"], {"placeName": "Caraquet, 1653966, New Brunswick, Canada",
                                         "GPID": "1653990,1653966,5004,3243"})
        self.assertEqual(p["date"], "07 JUL 1876")

    def test_angle_brackets_stripped(self):
        p = anc.build_fact_payload(self.data, desc="<b>x</b>")
        self.assertEqual(p["description"], "bx/b")

    def test_add_mode(self):
        tid = anc.event_type_id(self.data, "burial")
        self.assertEqual(tid, ("burial", "Burial"))
        self.assertEqual(anc.event_type_id(self.data, "Cause of Death")[0], "causeof_death")
        p = anc.build_fact_payload({**self.data, "assertionId": "0", "date": "", "place": "", "GPID": ""},
                                   date="1904", place="Pokemouche", add_type=tid)
        self.assertEqual((p["assertionId"], p["eventType"], p["title"], p["name"]["givenName"]),
                         ("0", "burial", "Burial", ""))
        with self.assertRaises(anc.AncError):
            anc.event_type_id(self.data, "Moonwalk")


def _fact(fid, t, date=None, place=None, desc=None, with_pid=None, cites=()):
    return {"type": t, "fact_id": fid, "date": date, "place": place, "desc": desc, "value": None,
            "with": {"pid": with_pid, "name": f"P{with_pid}"} if with_pid else None,
            "citation_ids": list(cites), "can_edit": True}


EUGENE_FACTS = [_fact("1", "Name"), _fact("2", "Birth", "abt 1858", "Somerville"),
                _fact("100000000007", "Marriage", "12 Apr 1906", "Manhattan", "cert 9069", "1000000007", ["c1"]),
                _fact("4", "Residence", "1900", "Cambridge")]


class FakeAncestry:
    """Just enough of Ancestry for op_set_fact. `server` decides what a save does to the facts."""

    def __init__(self, facts, server):
        self.facts, self.server, self.posts = [dict(f) for f in facts], server, []

    def person(self, pid, with_hints=True):
        return {"name": "Edward E Roe", "facts": [dict(f) for f in self.facts], "parents": [],
                "spouses": [{"pid": "1000000007"}, {"pid": "100000000010"}], "children": [], "siblings": []}

    def factedit(self, pid, assertion_id):
        d = anc.parse_factedit(FACTEDIT)
        d["newEventOptionsList"]["commonFactsList"].append({"key": "event_marriage", "value": "Marriage"})
        d["saveAssertionUrl"] = f"/x/assertion/{assertion_id}/save"
        d["spouses"] = [{"id": "1000000007", "attached": False}, {"id": "100000000010", "attached": False}]
        if str(assertion_id) == "0":
            d.update({"assertionId": "0", "date": "", "place": "", "GPID": "", "description": "", "eventType": {}})
        return d

    def place_suggest(self, text):
        return None

    def post(self, url, body):
        self.posts.append((url, body))
        return {"status": 200, "json": self.server(self, url, body)}


def add_marriage_server(fa, url, body):  # a correct add: a new fact, nested AttributeIds
    fa.facts.append(_fact("999", "Marriage", body["date"], anc.place_text(body["location"]), body["description"],
                          body.get("spouseId")))
    return {"AttributeIds": [["999"]]}


def overwrite_server(fa, url, body):  # the 2026-11-01 failure: the existing marriage is rewritten
    m = next(f for f in fa.facts if f["type"] == "Marriage")
    m.update(date=body["date"], place=anc.place_text(body["location"]), desc=body["description"],
             **{"with": {"pid": body.get("spouseId"), "name": "x"}})
    return {"AttributeIds": [m["fact_id"]]}


class TestSetFactTarget(unittest.TestCase):
    def test_refuses_when_type_exists(self):
        with self.assertRaises(anc.AncError) as cm:
            anc.pick_set_fact_target(EUGENE_FACTS, "Marriage")
        self.assertIn("100000000007", str(cm.exception))
        self.assertIn("--new", str(cm.exception))

    def test_adds_when_none_exists(self):
        self.assertIsNone(anc.pick_set_fact_target(EUGENE_FACTS, "Death"))

    def test_new_adds_even_when_one_exists(self):
        self.assertIsNone(anc.pick_set_fact_target(EUGENE_FACTS, "marriage", new=True))

    def test_fact_id_edits_exactly_that(self):
        self.assertEqual(anc.pick_set_fact_target(EUGENE_FACTS, "Marriage", "100000000007")["fact_id"],
                         "100000000007")
        for bad in (dict(fact_id="4"), dict(fact_id="nope"), dict(fact_id="100000000007", new=True)):
            with self.assertRaises(anc.AncError):
                anc.pick_set_fact_target(EUGENE_FACTS, "Marriage", **bad)

    def test_new_fact_id(self):
        after = EUGENE_FACTS + [_fact("999", "Marriage")]
        before = {f["fact_id"] for f in EUGENE_FACTS}
        self.assertEqual(anc.new_fact_id({"AttributeIds": [["999"]]}, before, after, "Marriage"), "999")
        self.assertEqual(anc.new_fact_id({"AttributeIds": ["999"]}, before, after, "Marriage"), "999")
        self.assertEqual(anc.new_fact_id({}, before, after, "Marriage"), "999")


class TestSetFactOp(unittest.TestCase):
    def setUp(self):
        self.logged = []
        self.patches = [mock.patch.object(anc, "log_change", self.logged.append),
                        mock.patch.object(anc.time, "sleep", lambda s: None)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def run_op(self, server, **kw):
        fa = FakeAncestry(EUGENE_FACTS, server)
        return fa, anc.op_set_fact(fa, "1000000008", "Marriage", date="18 Sep 1884", place="Boston",
                                   desc="entry 2760", spouse="100000000010", **kw)

    def test_no_flag_refuses_and_sends_nothing(self):
        fa = FakeAncestry(EUGENE_FACTS, add_marriage_server)
        with self.assertRaises(anc.AncError) as cm:
            anc.op_set_fact(fa, "1000000008", "Marriage", date="1884", apply=True)
        self.assertIn("100000000007", str(cm.exception))
        self.assertEqual(fa.posts, [])

    def test_new_dry_run_is_an_add(self):
        fa, r = self.run_op(add_marriage_server, new=True)
        self.assertEqual((r["mode"], r["will_send"]["assertionId"], r["will_send"]["spouseId"]),
                         ("add", "0", "100000000010"))
        self.assertEqual(r["same_type_before"][0]["fact_id"], "100000000007")
        self.assertEqual(fa.posts, [])

    def test_new_apply_verifies_and_keeps_old_marriage(self):
        fa, r = self.run_op(add_marriage_server, new=True, apply=True)
        self.assertEqual(r["problems"], [])
        self.assertTrue(r["verified"])
        self.assertEqual(self.logged[0]["fact_id"], "999")
        self.assertEqual(self.logged[0]["mode"], "add")

    def test_overwrite_is_caught(self):
        fa, r = self.run_op(overwrite_server, new=True, apply=True)
        self.assertFalse(r["verified"])
        text = " | ".join(r["problems"])
        self.assertIn("overwritten", text)
        self.assertIn("other fact changed: Marriage 100000000007 (12 Apr 1906", text)
        self.assertFalse(self.logged[0]["verified"])

    def test_other_fact_change_is_caught(self):
        def server(fa, url, body):
            out = add_marriage_server(fa, url, body)
            fa.facts[3]["date"] = "1910"
            return out
        fa, r = self.run_op(server, new=True, apply=True)
        self.assertTrue(any(p.startswith("other fact changed: Residence") for p in r["problems"]))

    def test_cli_exit_2_when_not_verified(self):
        fa = FakeAncestry(EUGENE_FACTS, overwrite_server)
        with mock.patch.object(anc, "Ancestry", lambda: mock.MagicMock(__enter__=lambda s: fa,
                                                                    __exit__=lambda s, *e: None)), \
                mock.patch("builtins.print"), mock.patch.dict(sys.modules, cdp=mock.MagicMock()):
            rc = anc.main(["set-fact", "1000000008", "Marriage", "--new", "--date", "1884",
                           "--spouse", "100000000010", "--apply"])
        self.assertEqual(rc, 2)


class TestHintRows(unittest.TestCase):
    ROWS = [("checkbox-Name-1793", "Merge this fact Name Different DIFFERENT"),
            ("cite-1:99person-name", "Merge this fact Name Different DIFFERENT Margaret Albert Cite source"),
            ("alternate-1:99person-name", "Merge this fact Name Different DIFFERENT Margaret Albert"),
            ("checkbox-Marriage\\ to\\ Charles-1793", "Merge this fact Marriage to Charles DOIRON Different X"),
            ("cite-1:99mui2", "Merge this fact Marriage to Charles DOIRON Different Date: 28 Jan 1828"),
            ("checkbox-2:99", "Include Charles DOIRON Add: Charles DOIRON Spouse of Margaret Albert")]

    def keep(self, accept):
        return [anc.hint_row_keep(i, l, accept) for i, l in self.ROWS]

    def test_kinds(self):
        self.assertEqual([anc.hint_row_kind(i) for i, _ in self.ROWS],
                         ["merge", "cite", "alternate", "merge", "cite", "include"])
        self.assertEqual(anc.hint_row_fact(self.ROWS[3][1]), "Marriage to Charles DOIRON")
        self.assertEqual(anc.hint_row_fact(self.ROWS[5][1]), "Charles DOIRON")

    def test_accept_marriage_only(self):
        self.assertEqual(self.keep(["Marriage"]), [False, False, False, True, True, False])

    def test_cite_only_and_include(self):
        self.assertEqual(self.keep(["cite:Name", "include:Charles DOIRON"]),
                         [False, True, False, False, False, True])

    def test_nothing(self):
        self.assertEqual(self.keep([]), [False] * 6)


class TestHintRowsLive(unittest.TestCase):
    """Labels as rendered on 2026-11-01 for a 1899 Boston marriage hint."""
    ROWS = [{"id": "checkbox-Name-1", "label": "Merge this fact Name Different DIFFERENT", "checked": False},
            {"id": "cite-1:99person-name", "label": "Merge this fact Name Different DIFFERENT John Doe",
             "checked": True},
            {"id": "checkbox-Marriage\\ to\\ Mary\\ Doe-2", "label": "Merge this fact Marriage to Mary Doe",
             "checked": False},
            {"id": "cite-1:99mui3", "label": "Merge this fact Marriage to Mary Doe Date: 29 Nov 1899 Place: "
             "Boston", "checked": True},
            {"id": "checkbox-4:99", "label": "Include Mary Doe Add: Mary Doe Spouse of John",
             "checked": False}]

    def test_marriage_cite_label(self):
        self.assertEqual(anc.hint_row_fact(self.ROWS[3]["label"]), "Marriage to Mary Doe")
        self.assertEqual(anc.hint_row_fact(self.ROWS[2]["label"]), "Marriage to Mary Doe")
        self.assertTrue(anc.hint_row_keep("cite-1:99mui3", self.ROWS[3]["label"], ["cite:Marriage"]))

    def test_cite_only_marriage_is_already_settled(self):
        self.assertIsNone(anc.next_hint_click(self.ROWS, ["cite:Name", "cite:Marriage"]))

    def test_next_click_and_cycle(self):
        seen = set()
        self.assertEqual(anc.next_hint_click(self.ROWS, ["cite:Name"], seen), "cite-1:99mui3")
        self.assertIsNone(anc.next_hint_click(self.ROWS, ["cite:Name"], seen))  # same state again: cycle

    def test_related_person_rows_stay_off(self):
        rows = self.ROWS + [{"id": "cite-4:99person-name", "label": "Name Different DIFFERENT Mary Doe",
                             "checked": True}]
        self.assertFalse(anc.hint_row_want(rows[-1], rows, ["cite:Name"]))
        self.assertTrue(anc.hint_row_want(rows[-1], rows, ["cite:Name", "include:Mary Doe"]))
        self.assertTrue(anc.hint_row_want(rows[1], rows, ["cite:Name"]))

    def test_include_nodes(self):
        self.assertEqual(anc.include_nodes_for(self.ROWS, ["include:Mary Doe"]), ["4:99"])
        self.assertEqual(anc.include_nodes_for(self.ROWS, ["cite:Name"]), [])


REL = {"1000000004:1030:000000000": {"1000000006:1030:000000000": ["F"], "1000000005:1030:000000000": ["W"]},
       "1000000005:1030:000000000": {"1000000004:1030:000000000": ["H"]}}
UP_CITE_ONLY = {  # default compare state: cite on the existing Name and Marriage
    "Nodes": {"1:99": {"EvidencePointers": ["1000000004:1030:000000000", "1000000001:61585"], "HintId": "1000000000003",
                       "Events": [{"AssertionId": "10000000003", "CiteSource": True, "Type": "Marriage"}],
                       "Names": [{"Given": "John Q", "Surname": "Doe", "Suffix": "",
                                  "AssertionId": "10000000001", "CiteSource": True}],
                       "Family": {"Father": "", "Mother": "", "Siblings": [], "FamilyUnits": [{"Wife": "", "Children": []}]}}},
    "TreeRelationshipsMap": REL}
UP_EXISTING_SPOUSE = {  # spouse include ticked; the spouse node points at Maria already in the tree
    "Nodes": {"4:99": {"EvidencePointers": ["1000000005:1030:000000000", "1000000002:61585"],
                       "Names": [{"Given": "Maria", "Surname": "Doe", "AssertionId": "10000000002", "CiteSource": True}],
                       "Family": {"FamilyUnits": [{"Husband": "1:99", "Children": []}]}},
              "1:99": {"EvidencePointers": ["1000000004:1030:000000000", "1000000001:61585"], "HintId": "1000000000003",
                       "Names": [{"Given": "John Q", "Surname": "Doe", "AssertionId": "10000000001", "CiteSource": True}],
                       "Family": {"FamilyUnits": [{"Wife": "4:99", "Children": []}]}}},
    "TreeRelationshipsMap": REL}
UP_NEW = {  # 1900 census defaults on D. E. Dugan: new Marriage + Residence, and a new person
    "Nodes": {"1:99": {"EvidencePointers": ["100000000008:1030:000000000", "18439804:7602"], "HintId": "1000000000002",
                       "Events": [{"AssertionId": "100000000019", "CiteSource": True, "Type": "Birth"},
                                  {"Date": "1887", "Place": "Warren, Warren, Pennsylvania, USA", "Type": "Marriage",
                                   "Relationship": {"EventId": "mui9", "NodeId": "2:99"}, "CiteSource": True},
                                  {"Date": "1900", "Place": "Olean, Cattaraugus, New York, USA", "Type": "Residence",
                                   "Description": "Head", "CiteSource": True}],
                       "Names": [{"Given": "D. E.", "Surname": "Dugan", "AssertionId": "100000000018", "CiteSource": True}],
                       "Family": {"FamilyUnits": [{"Wife": "2:99", "Children": []}]}},
              "2:99": {"EvidencePointers": ["18439805:7602"],
                       "Names": [{"Given": "Lizzie M", "Surname": "Dugan"}],
                       "Events": [{"Date": "1900", "Type": "Residence", "CiteSource": True}],
                       "Family": {"FamilyUnits": [{"Husband": "1:99", "Children": []}]}}},
    "TreeRelationshipsMap": {}}


class TestHintUpload(unittest.TestCase):
    BEFORE = {"name": "John Q Doe", "facts": [
        {"fact_id": "10000000003", "type": "Marriage", "date": "29 Nov 1899", "place": "Boston, Massachusetts, USA"}]}

    def test_cite_only(self):
        an = anc.analyze_hint_upload(UP_CITE_ONLY, "1000000004")
        self.assertEqual(an["target"], "1:99")
        self.assertEqual([(c["type"], c["fact_id"]) for c in an["cites"]],
                         [("Name", "10000000001"), ("Marriage", "10000000003")])
        self.assertEqual((an["new_facts"], an["new_people"], an["new_links"], an["fact_updates"]), ([], [], [], []))
        self.assertEqual(anc.upload_problems(an, ["cite:Name", "cite:Marriage"], before=self.BEFORE), [])
        self.assertIn("cite the record on John Q Doe's Marriage (fact 10000000003)", anc.describe_upload(an))

    def test_existing_spouse_include_needs_include(self):
        an = anc.analyze_hint_upload(UP_EXISTING_SPOUSE, "1000000004")
        self.assertEqual(an["nodes"]["4:99"]["tree_pid"], "1000000005")
        self.assertEqual((an["new_people"], an["new_links"]), ([], []))  # link already in the tree
        probs = anc.upload_problems(an, ["cite:Name"], before=self.BEFORE)
        self.assertEqual(len(probs), 1)
        self.assertIn("without include", probs[0])
        self.assertEqual(anc.upload_problems(an, ["cite:Name", "include:Mary Doe"], ["4:99"], self.BEFORE), [])

    def test_new_person_and_facts(self):
        an = anc.analyze_hint_upload(UP_NEW, "100000000008")
        self.assertEqual(an["new_people"], [{"node": "2:99", "name": "Lizzie M Dugan"}])
        self.assertEqual(sorted(f["type"] for f in an["new_facts"] if f["node"] == "1:99"), ["Marriage", "Residence"])
        self.assertEqual(len(an["new_links"]), 1)
        probs = anc.upload_problems(an, ["Residence", "cite:Birth"], before={"name": "D. E. Dugan", "facts": []})
        text = " | ".join(probs)
        self.assertIn("new person 'Lizzie M Dugan'", text)
        self.assertIn("new Marriage fact", text)
        self.assertNotIn("new Residence fact (1900 Olean", text)
        self.assertIn("would link", text)

    def test_value_change_and_rename(self):
        up = json.loads(json.dumps(UP_CITE_ONLY))
        up["Nodes"]["1:99"]["Events"][0].update({"Date": "1899"})
        up["Nodes"]["1:99"]["Names"][0]["Given"] = "John"
        an = anc.analyze_hint_upload(up, "1000000004")
        probs = anc.upload_problems(an, ["cite:Marriage", "cite:Name"], before=self.BEFORE)
        self.assertTrue(any("would change Marriage" in p for p in probs))
        self.assertTrue(any("would rename" in p for p in probs))
        self.assertEqual(anc.upload_problems(an, ["Marriage", "Name"], before=self.BEFORE), [])


class TestStructural(unittest.TestCase):
    P = {"pid": "1", "name": "A B", "surname": "O'Doe", "sex": "Male",
         "facts": [{"type": "Name", "fact_id": "10", "citation_ids": ["c1"]},
                   {"type": "Birth", "fact_id": "11", "date": "abt 1874", "place": "Cork", "citation_ids": ["c1", "c2"]},
                   {"type": "Residence", "fact_id": "12", "date": None, "place": "E.d. 1", "citation_ids": ["c2"]}],
         "sources": [{"citation_id": "c1", "title": "1911 England Census", "collection_id": "2352", "record_id": "9",
                      "fact_ids": ["10", "11"]},
                     {"citation_id": "c2", "title": "1855", "collection_id": "7181", "record_id": "5", "fact_ids": ["11", "12"]}],
         "parents": [], "spouses": [{"pid": "2"}], "children": [], "siblings": []}

    def test_check_deletable(self):
        for t in ("Name", "Gender"):
            with self.assertRaises(anc.AncError):
                anc.check_deletable({"type": t, "fact_id": "1"})
        with self.assertRaises(anc.AncError):
            anc.check_deletable(None)
        anc.check_deletable({"type": "Residence", "fact_id": "12", "can_edit": True})

    def test_fact_snapshot_keeps_attached_citations(self):
        snap = anc.fact_snapshot({"type": "Residence", "fact_id": "12"},
                                 {"date": None, "place": "E.d. 1, Amity", "citations": [
                                     {"id": "c2", "title": "1855", "attached": True, "databaseId": "7181", "recordId": "5"},
                                     {"id": "c9", "title": "x", "attached": False}]})
        self.assertEqual([c["id"] for c in snap["editor"]["citations_attached"]], ["c2"])

    def test_find_source(self):
        self.assertEqual(anc.find_source(self.P, citation_id="c1")["title"], "1911 England Census")
        self.assertEqual(anc.find_source(self.P, record="2352:9")["citation_id"], "c1")
        self.assertEqual(anc.find_source(self.P, record="5")["citation_id"], "c2")
        with self.assertRaises(anc.AncError):
            anc.find_source(self.P, citation_id="nope")

    def test_compare_views_ignore_dropped_citation(self):
        after = json.loads(json.dumps(self.P))
        after["sources"] = after["sources"][1:]
        for f in after["facts"]:
            f["citation_ids"] = [c for c in f["citation_ids"] if c != "c1"]
        self.assertEqual(anc.sources_view(self.P, drop="c1"), anc.sources_view(after))
        self.assertEqual(anc.facts_except(self.P, drop_citation="c1"), anc.facts_except(after, drop_citation="c1"))
        self.assertNotEqual(anc.facts_except(self.P), anc.facts_except(after))
        self.assertEqual(len(anc.facts_except(self.P, ["12"])), 2)

    def test_merge_guard(self):
        keep = {**self.P, "surname": "Doe"}
        drop = {**self.P, "pid": "3", "surname": "Doe",
                "facts": [{"type": "Birth", "fact_id": "21", "date": "1876"}]}
        self.assertEqual(anc.merge_guard(keep, drop), [])
        self.assertEqual(anc.surname_root("McDonald"), "donald")  # Mc/Mac/O prefixes are ignored
        far = {**drop, "facts": [{"type": "Birth", "fact_id": "21", "date": "1880"}]}
        self.assertTrue(any("more than 2" in g for g in anc.merge_guard(keep, far)))
        other = {**drop, "surname": "Warner"}
        self.assertTrue(any("surnames differ" in g for g in anc.merge_guard(keep, other)))
        self.assertTrue(any("same person" in g for g in anc.merge_guard(keep, keep)))
        nobirth = {**drop, "facts": []}
        self.assertTrue(any("birth year missing" in g for g in anc.merge_guard(keep, nobirth)))

    def test_merge_diff(self):
        keep = {**self.P, "siblings": [{"pid": "3"}]}
        drop = {**self.P, "pid": "3", "facts": [{"type": "Death", "fact_id": "30", "date": "1870", "place": "TX"}],
                "sources": [{"citation_id": "z", "title": "1850 census", "collection_id": "8054", "record_id": "1"}],
                "children": [{"pid": "7"}]}
        d = anc.merge_diff(keep, drop)
        self.assertEqual([f["type"] for f in d["facts_only_on_drop"]], ["Death"])
        self.assertEqual(d["family_only_on_drop"]["children"], ["7"])
        self.assertTrue(d["drop_listed_as_sibling_of_keep"])
        self.assertEqual(d["sources_only_on_drop"], ["1850 census"])

    def test_unlink_card(self):
        cards = [{"fullName": "Albert Elder", "isPreferred": True, "parentType": "M", "relationshipId": "1000000009",
                  "type": "F"},
                 {"fullName": "Arthur Poe", "parentType": "M", "relationshipId": "1000000010", "type": "H"}]
        c = anc.pick_unlink_card(cards, "1000000009", ("F", "M"))
        self.assertEqual(anc.unlink_body(c), {"type": "F", "parentType": "M"})
        with self.assertRaises(anc.AncError):
            anc.pick_unlink_card(cards, "1000000009", ("H", "W"))

    def test_marriage_spouse_payload(self):
        data = {"date": "9 Nov 1886", "description": "", "spouses": [
            {"name": "D. E. Dugan", "id": "100000000008", "attached": False}]}
        base = {"assertionId": "100000000020", "location": {"placeName": "Warren", "GPID": "1"}, "spouseId": None}
        p = anc.set_marriage_spouse(base, data, "100000000008")
        self.assertEqual((p["isRelationship"], p["spouseId"], p["originalSpouseId"]), (True, "100000000008", None))
        self.assertEqual(p["originalLocation"], {"placeName": "Warren", "GPID": "1"})
        with self.assertRaises(anc.AncError):
            anc.set_marriage_spouse(base, data, "999")

    def test_hint_card_ignore_url(self):
        html = ('<section class="hintCard" data-hintid="1000000000001" data-hinttype="4"><h2>Dreadnought</h2>'
                '<button id="1000000000001" class="ignoreButton ancBtn" data-deferurl="/hintsui-personhints/api/'
                'DeferHint?treeId=000000000&amp;personId=100000000009&amp;hintId=1000000000001" '
                'data-ignoreurl="/hintsui-personhints/api/IgnoreHint?treeId=000000000&amp;personId=100000000009'
                '&amp;hintId=1000000000001&amp;suppressConfirmation=true">Ignore</button></section>')
        h = anc.parse_hints_html(html)[0]
        self.assertEqual(h["ignore_url"], "https://www.ancestry.com/hintsui-personhints/api/IgnoreHint?treeId=000000000"
                                          "&personId=100000000009&hintId=1000000000001&suppressConfirmation=true")
        self.assertIn("DeferHint", h["defer_url"])


class TestFsNp(unittest.TestCase):
    def test_fs_url(self):
        u = anc.build_fs_search_url({"first": "John", "last": "Doe", "birth_year": "1882-1884",
                                     "birth_place": "Ireland"}, count=5)
        for part in ("q.givenName=John", "q.birthLikeDate.from=1882", "q.birthLikeDate.to=1884",
                     "q.birthLikePlace=Ireland", "count=5"):
            self.assertIn(part, u)
        self.assertIn("q.deathLikeDate.from=1900&q.deathLikeDate.to=1900",
                      anc.build_fs_search_url({"death_year": 1900}))

    def test_fs_search_json(self):
        j = {"results": 27897, "entries": [{"id": "M2VP-KNW", "score": 5.9, "content": {"gedcomx": {
            "persons": [
                {"identifiers": {"http://gedcomx.org/Persistent": ["https://www.familysearch.org/ark:/61903/1:1:M2VP-KNM"]},
                 "display": {"name": "John Mulcahy", "role": "Principal"},
                 "fields": [{"type": "http://gedcomx.org/RelationshipToHead", "values": [{"text": "Head"}]}]},
                {"identifiers": {"http://gedcomx.org/Persistent": ["https://www.familysearch.org/ark:/61903/1:1:M2VP-KNW"]},
                 "display": {"name": "John Doe", "birthDate": "1883", "birthPlace": "Ireland",
                             "role": "Principal"},
                 "facts": [{"type": "http://gedcomx.org/Census", "date": {"original": "1910"},
                            "place": {"original": "Somerville Ward 3, Middlesex, Massachusetts"}}]}],
            "sourceDescriptions": [{"titles": [{"value": 'Household of John Mulcahy, "United States, Census, 1910"'}]}],
        }}}]}
        out = anc.parse_fs_search_json(j)
        r = out["rows"][0]
        self.assertEqual(out["total"], 27897)
        self.assertEqual((r["name"], r["collection"], r["birth"]),
                         ("John Doe", "United States, Census, 1910", "1883 Ireland"))
        self.assertEqual(r["ark"], "https://www.familysearch.org/ark:/61903/1:1:M2VP-KNW")
        self.assertEqual(r["facts"][0], {"type": "Census", "date": "1910",
                                         "place": "Somerville Ward 3, Middlesex, Massachusetts"})
        self.assertEqual(r["others"][0]["relationship"], "Head")

    def test_fs_record_html(self):
        h = """<h1>John Doe</h1>
        <table><tr><th>Digital Folder Number</th><td>700000001</td></tr></table>
        <table><tr><th><p>Name</p></th><td><strong>John Doe</strong></td></tr>
               <tr><th>Age</th><td>27</td></tr></table>
        <div><h2>Cite This Record</h2><p>"United States, Census, 1910", FamilySearch</p><button>Copy Citation</button></div>
        <a href="/ark:/61903/3:1:33S7-9RNY-P19?view=index">image</a>"""
        r = anc.parse_fs_record_html(h)
        self.assertEqual(r["person"], {"Name": "John Doe", "Age": "27"})
        self.assertEqual(r["document"], {"Digital Folder Number": "700000001"})
        self.assertTrue(r["image_url"].startswith("https://www.familysearch.org/ark:/61903/3:1:33S7"))
        self.assertEqual(r["citation"], '"United States, Census, 1910", FamilySearch')

    def test_np_search_and_ocr(self):
        j = {"recordCount": 365, "records": [{"type": "page", "publication": {"name": "The Daily Item",
             "location": "Lynn, Massachusetts"}, "page": {"date": "1955-06-14", "id": 700000004,
             "pageNumber": "14", "viewerUrl": "https://www.newspapers.com/image/700000004?terms=x"}}]}
        out = anc.parse_np_search_json(j)
        self.assertEqual(out["rows"][0]["image_id"], 700000004)
        paras = [{"text": "nothing here", "id": "a"},
                 {"text": "Box score: SPRINGFIELD (2) beat King and Court; Jim Doe pitched", "id": "b",
                  "rectangle": {"x1": 1}}]
        comp = zlib.compressobj(wbits=-15)
        blob = base64.b64encode(comp.compress(json.dumps(paras).encode()) + comp.flush()).decode()
        dec = anc.decode_np_paragraphs(blob)
        self.assertEqual(dec, paras)
        terms = anc.np_terms('"Doe" "Springfield"')
        self.assertEqual(terms, ["Doe", "Springfield"])
        sn = anc.np_snippets(dec, terms)
        self.assertEqual(len(sn), 1)
        self.assertEqual(sn[0]["terms_in_paragraph"], ["doe", "springfield"])
        self.assertIn("Jim Doe", sn[0]["text"])

    def test_np_url(self):
        u = anc.build_np_search_url('"Doe" "Springfield"', 1955, None, 5)
        self.assertIn("keyword=%22Doe%22%20%22Springfield%22", u)
        self.assertIn("date-start=1955", u)
        self.assertIn("date-end=1955", u)


def _p(pid, name, living=False, facts=(), parents=(), spouses=(), children=(), siblings=(), sources=()):
    rel = lambda xs: [{"pid": x, "name": f"P{x}"} for x in xs]
    return {"pid": pid, "name": name, "living": living, "facts": [dict(f) for f in facts],
            "parents": rel(parents), "spouses": rel(spouses), "children": rel(children), "siblings": rel(siblings),
            "sources": [dict(s) for s in sources], "notes_count": 0, "media_count": 0,
            "notes": {"stickies": [], "legacy_note": None}}


def roberdye_family():
    """Lady Roberdye (D) married to Thomas (T), mother of John (J); Thomas has a second wife W."""
    src = {"citation_id": "c9", "title": "Ancestry Family Trees", "collection_id": "1030", "record_id": None,
           "fact_ids": []}
    return {
        "D": _p("D", "Lady Roberdye", facts=[_fact("d1", "Birth", "1547"), _fact("m1", "Marriage", "1570", with_pid="T")],
                spouses=["T"], children=["J"], sources=[src]),
        "T": _p("T", "Thomas Wright", facts=[_fact("t1", "Birth", "1545"), _fact("m1", "Marriage", "1570", with_pid="D")],
                spouses=["D", "W"], children=["J"]),
        "W": _p("W", "Second wife", spouses=["T"]),
        "J": _p("J", "John Wright", facts=[_fact("j1", "Birth", "1575")], parents=["T", "D"], sources=[src]),
    }


def only_parent_family():
    """D is the only parent of B and, with X, a parent of A; C is A's half-sibling through X."""
    return {
        "D": _p("D", "Deleted", facts=[_fact("d1", "Birth", "1500")], spouses=["X"], children=["A", "B"]),
        "X": _p("X", "Other parent", spouses=["D"], children=["A", "C"]),
        "A": _p("A", "Child A", parents=["D", "X"], siblings=["B", "C"]),
        "B": _p("B", "Child B", parents=["D"], siblings=["A"]),
        "C": _p("C", "Child C", parents=["X"], siblings=["A"]),
    }


def drop_only_parent(a, pid):
    """What Ancestry does: the person goes, and children who shared only that parent stop being siblings."""
    kids = [x["pid"] for x in a.people[pid]["children"]]
    a.remove(pid)
    for k in kids:
        a.people[k]["siblings"] = [s for s in a.people[k]["siblings"]
                                   if s["pid"] not in kids or set(x["pid"] for x in a.people[k]["parents"])
                                   & set(x["pid"] for x in a.people[s["pid"]]["parents"])]


class FakeTreeAncestry:
    """People by pid; a deleted pid raises like a missing person page."""

    def __init__(self, people):
        self.people, self.deleted, self.reads = people, set(), []

    def person(self, pid, with_hints=True):
        self.reads.append(pid)
        if pid in self.deleted or pid not in self.people:
            raise anc.AncError("person-data block not found")
        return json.loads(json.dumps(self.people[pid]))

    def person_model(self, pid):
        if pid in self.deleted or pid not in self.people:
            raise anc.AncError(f"HTTP 404 for /family-tree/person/tree/{anc.TREE_ID}/person/{pid}/facts")
        self.person(pid)
        return {"personId": pid}

    def remove(self, pid, drop_marriage=True):
        self.deleted.add(pid)
        for p in self.people.values():
            for k in ("parents", "spouses", "children", "siblings"):
                p[k] = [x for x in p[k] if x["pid"] != pid]
            if drop_marriage:
                p["facts"] = [f for f in p["facts"] if (f.get("with") or {}).get("pid") != pid]


def fake_click(server=None, url_pid=None, name=None):
    """Stands in for click_delete_person: builds the modal's request and lets decide() rule on it."""
    def click(a, pid, decide):
        target = url_pid or pid
        url = f"https://www.ancestry.com/family-tree/person/tree/{anc.TREE_ID}/person/{target}/removePerson"
        body = json.dumps({"name": name or a.people[pid]["name"]})
        sent = bool(decide(url, body))
        if sent:
            (server or (lambda a, p: a.remove(p)))(a, target)
        return [{"url": url, "body": body, "sent": sent}]
    return click


class TestDeletePerson(unittest.TestCase):
    def setUp(self):
        self.logged = []
        fd, self.keep = tempfile.mkstemp(suffix=".txt")
        with os.fdopen(fd, "w") as fh:
            fh.write("# keep list\n1000000003\n\n  123  \n")
        self.patches = [mock.patch.object(anc, "log_change", self.logged.append),
                        mock.patch.object(anc.time, "sleep", lambda s: None),
                        mock.patch.object(anc, "_person_light", lambda a, pid: a.person(pid))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        os.remove(self.keep)

    def run_op(self, fa, pid="D", click=None, **kw):
        with mock.patch.object(anc, "click_delete_person", click or fake_click()):
            return anc.op_delete_person(fa, pid, keep_file=self.keep, **kw)

    def test_keep_list(self):
        self.assertEqual(anc.read_keep_list(self.keep), {"1000000003", "123"})
        with self.assertRaises(anc.AncError):
            anc.read_keep_list(self.keep + ".missing")

    def test_keep_list_one_pid_per_line(self):
        # the 20:59 rewrite put every word on its own line: comment words and bare words must not count
        with open(self.keep, "w") as fh:
            fh.write("#\n# 999 commented out\n555\nRobert\n10000000004\n12a\n-7\n# 444\n777 # trailing\n"
                     "\t888\t\n\n")
        self.assertEqual(anc.read_keep_list(self.keep), {"555", "10000000004", "888"})

    def test_guard(self):
        ok = _p("5", "Old", facts=[_fact("1", "Birth", "abt 1550")])
        self.assertEqual(anc.delete_guard(ok, set()), [])
        self.assertIn("marked living", anc.delete_guard({**ok, "living": True}, set()))
        self.assertTrue(anc.delete_guard(_p("5", "x", facts=[_fact("1", "Birth", "12 May 1926")]), set()))
        self.assertTrue(anc.delete_guard(_p("5", "x", facts=[_fact("1", "Baptism", "1930")]), set()))
        self.assertEqual(anc.delete_guard(_p("5", "x", facts=[_fact("1", "Birth", "1925")]), set()), [])
        self.assertIn("on the keep list", anc.delete_guard(ok, {"5"}))
        with mock.patch.object(anc, "NEVER_DELETE", {"1000000003"}):  # ANC_NEVER_DELETE protects a pid
            self.assertIn("on the keep list", anc.delete_guard({**ok, "pid": "1000000003"}, set()))
        self.assertTrue(anc.delete_guard({**ok, "pid": "0"}, set()))

    def test_request_check(self):
        u = f"https://www.ancestry.com/family-tree/person/tree/{anc.TREE_ID}/person/5/removePerson"
        self.assertIsNone(anc.removeperson_problem(u, '{"name":"Ann"}', "5", "Ann"))
        self.assertTrue(anc.removeperson_problem(u.replace("/5/", "/6/"), '{"name":"Ann"}', "5", "Ann"))
        self.assertTrue(anc.removeperson_problem(u, '{"name":"Bob"}', "5", "Ann"))
        self.assertTrue(anc.removeperson_problem(u, "name=Ann", "5", "Ann"))
        # the modal sends the name as stored: entities, curly quotes, odd spaces
        for sent, read in (("Robert 'Count of Meaux &amp; Chalon' De Vermandois",
                            "Robert 'Count of Meaux & Chalon' De Vermandois"),
                           ('King Geoffrey I  "Graymantle" ', 'King Geoffrey I "Graymantle"'),
                           (" Renaud I of Chateau-Gonthier", "Renaud I of Chateau-Gonthier"),
                           ("Geoffrey I “Le Martel” de Preuilly", 'Geoffrey I "Le Martel" de Preuilly'),
                           ("Bouchard d’Nevers", "Bouchard d'Nevers"),
                           ("Ann&nbsp;Lee", "Ann Lee"), ("&#39;Ann&#x27;", "'Ann'")):
            self.assertIsNone(anc.removeperson_problem(u, json.dumps({"name": sent}), "5", read), sent)
            self.assertIsNone(anc.removeperson_problem(u, json.dumps({"name": read}), "5", sent), read)
        # normalising must not make different names equal
        self.assertTrue(anc.removeperson_problem(u, json.dumps({"name": "Ann &amp; Bob"}), "5", "Ann Bob"))
        self.assertTrue(anc.removeperson_problem(u, json.dumps({"name": "Ann Lee"}), "5", "AnnLee"))
        self.assertTrue(anc.removeperson_problem(u, json.dumps({"name": "ann lee"}), "5", "Ann Lee"))
        self.assertTrue(anc.removeperson_problem(u, json.dumps({"name": None}), "5", "Ann"))
        self.assertTrue(anc.removeperson_problem(u, json.dumps({"name": ""}), "5", ""))

    def test_relative_check(self):
        fam = roberdye_family()
        before = anc._rel_snap(fam["T"])
        fa = FakeTreeAncestry(fam)
        fa.remove("D")
        self.assertEqual(anc.relative_check("D", before, anc._rel_snap(fa.people["T"]))[0], [])
        # the marriage shared with the deleted wife going is only a note
        notes = anc.relative_check("D", before, anc._rel_snap(fa.people["T"]))[1]
        self.assertIn("Marriage m1 shared with the deleted person removed", " ".join(notes))
        # an Unknown placeholder appearing is a note, not a problem
        after = anc._rel_snap(fa.people["T"])
        after["family"]["spouses"] = sorted(after["family"]["spouses"] + ["0"])
        p, n = anc.relative_check("D", before, after)
        self.assertEqual(p, [])
        self.assertIn("Unknown placeholder in spouses added", " ".join(n))
        # losing another link, or another fact, is a problem
        lost = anc._rel_snap(fa.people["T"])
        lost["family"]["spouses"] = []
        self.assertIn("spouses changed", " ".join(anc.relative_check("D", before, lost)[0]))
        lost = anc._rel_snap(fa.people["T"])
        lost["facts"] = []
        self.assertIn("facts changed", " ".join(anc.relative_check("D", before, lost)[0]))
        self.assertTrue(anc.relative_check("D", before, None)[0])

    def test_relative_check_citation_loses_shared_fact(self):
        # seen live 2026-11-02 (Guilliame Blanchard): the removed shared Marriage drops out of the
        # fact list of the citation that backed it; same citation and record otherwise
        fam = roberdye_family()
        before = anc._rel_snap(fam["T"])
        src = {"citation_id": "c9", "title": "Marriages", "collection_id": "7836", "record_id": "1",
               "fact_ids": ["t1", "m1"]}
        before["sources"] = [src]
        fa = FakeTreeAncestry(fam)
        fa.remove("D")
        after = anc._rel_snap(fa.people["T"])
        after["sources"] = [{**src, "fact_ids": ["t1"]}]
        p, n = anc.relative_check("D", before, after)
        self.assertEqual(p, [])
        self.assertIn("citation c9 no longer lists the shared Marriage m1", " ".join(n))
        # any other source change is still a problem
        for bad in ([{**src, "fact_ids": ["m1"]}], [], [{**src, "fact_ids": ["t1"], "record_id": "2"}],
                    [{**src, "fact_ids": ["t1"]}, {**src, "citation_id": "c10"}]):
            after["sources"] = bad
            self.assertIn("sources changed", " ".join(anc.relative_check("D", before, after)[0]), bad)
        # a citation that backed only the shared Marriage may go with it
        before["sources"] = [src, {**src, "citation_id": "c11", "fact_ids": ["m1"]}]
        after["sources"] = [{**src, "fact_ids": ["t1"]}]
        p, n = anc.relative_check("D", before, after)
        self.assertEqual(p, [])
        self.assertIn("citation c11 no longer lists the shared Marriage m1", " ".join(n))

    def test_relative_check_siblings_through_deleted_parent(self):
        # D is the only parent of B and a parent of A (with X); C is A's half-sibling through X.
        fam = only_parent_family()
        before = {k: anc._rel_snap(fam[k]) for k in ("A", "B", "X")}
        fa = FakeTreeAncestry(fam)
        drop_only_parent(fa, "D")
        kids = ["A", "B"]
        for k in ("A", "B", "X"):
            p, n = anc.relative_check("D", before[k], anc._rel_snap(fa.people[k]), kids)
            self.assertEqual(p, [], k)
        p, n = anc.relative_check("D", before["A"], anc._rel_snap(fa.people["A"]), kids)
        self.assertIn("sibling of B", " ".join(n))
        # Ancestry drops full siblings too (the Robert Ogle delete): both still list mother M, siblings gone
        ogle = {"R": _p("R", "Robert Ogle", children=["K1", "K2"], spouses=["M"]),
                "M": _p("M", "Mother", children=["K1", "K2"], spouses=["R"]),
                "K1": _p("K1", "Kid 1", parents=["R", "M"], siblings=["K2"]),
                "K2": _p("K2", "Kid 2", parents=["R", "M"], siblings=["K1"])}
        b1 = anc._rel_snap(ogle["K1"])
        a1 = anc._rel_snap(_p("K1", "Kid 1", parents=["M"]))
        self.assertEqual(anc.relative_check("R", b1, a1, ["K1", "K2"])[0], [])
        a1 = anc._rel_snap(_p("K1", "Kid 1", parents=[]))  # but losing the mother too is damage
        self.assertIn("parents changed", " ".join(anc.relative_check("R", b1, a1, ["K1", "K2"])[0]))
        # without the deleted person's children it is still a problem
        self.assertIn("siblings changed", " ".join(
            anc.relative_check("D", before["A"], anc._rel_snap(fa.people["A"]))[0]))
        # losing a sibling who was not the deleted person's child is a problem
        lost = anc._rel_snap(fa.people["A"])
        lost["family"]["siblings"] = []
        self.assertIn("siblings changed", " ".join(anc.relative_check("D", before["A"], lost, kids)[0]))
        # a sibling appearing is a problem
        extra = anc._rel_snap(fa.people["B"])
        extra["family"]["siblings"] = ["Z"]
        self.assertIn("siblings changed", " ".join(anc.relative_check("D", before["B"], extra, kids)[0]))
        # a relative who was not the deleted person's child may not lose siblings either
        sp = anc._rel_snap(_p("S", "Spouse", spouses=["D"], siblings=["A"]))
        sp_after = anc._rel_snap(_p("S", "Spouse"))
        self.assertIn("siblings changed", " ".join(anc.relative_check("D", sp, sp_after, kids)[0]))
        # other family lists still fail as before
        lost = anc._rel_snap(fa.people["A"])
        lost["family"]["parents"] = []
        self.assertIn("parents changed", " ".join(anc.relative_check("D", before["A"], lost, kids)[0]))

    def test_apply_only_parent_siblings_verified(self):
        fa = FakeTreeAncestry(only_parent_family())
        r = self.run_op(fa, click=fake_click(drop_only_parent), apply=True)
        self.assertTrue(r["verified"], r["problems"])
        self.assertTrue(any("sibling" in n for n in r["notes"]), r["notes"])

    def test_dry_run_sends_and_logs_nothing(self):
        fa = FakeTreeAncestry(roberdye_family())
        r = self.run_op(fa)
        self.assertTrue(r["dry_run"])
        self.assertEqual(fa.deleted, set())
        self.assertEqual(self.logged, [])
        self.assertEqual(r["will_send"]["body"], {"name": "Lady Roberdye"})

    def test_apply_snapshots_first_then_verifies(self):
        fa = FakeTreeAncestry(roberdye_family())
        order = []

        def server(a, pid):
            order.append(("deleted", [x["op"] for x in self.logged]))
            a.remove(pid)
        r = self.run_op(fa, click=fake_click(server), apply=True, evidence="member trees only", confidence="high")
        self.assertEqual(order, [("deleted", ["delete-person:snapshot"])])
        self.assertTrue(r["verified"], r["problems"])
        snap = self.logged[0]["before"]
        self.assertEqual(snap["person"]["name"], "Lady Roberdye")
        self.assertEqual(sorted(snap["relatives"]), ["J", "T"])
        self.assertEqual(self.logged[1]["op"], "delete-person")
        self.assertTrue(self.logged[1]["verified"])

    def test_apply_catches_collateral_damage(self):
        fa = FakeTreeAncestry(roberdye_family())

        def server(a, pid):
            a.remove(pid)
            a.people["J"]["parents"] = []  # the child lost his father too
        r = self.run_op(fa, click=fake_click(server), apply=True)
        self.assertFalse(r["verified"])
        self.assertTrue(any("John Wright: parents changed" in p for p in r["problems"]))

    def test_apply_catches_person_still_there(self):
        fa = FakeTreeAncestry(roberdye_family())
        r = self.run_op(fa, click=fake_click(lambda a, p: None), apply=True)
        self.assertIn("person still exists", r["problems"])

    def test_wrong_request_is_blocked(self):
        fa = FakeTreeAncestry(roberdye_family())
        for click in (fake_click(url_pid="J"), fake_click(name="Somebody else")):
            with self.assertRaises(anc.AncError):
                self.run_op(fa, click=click, apply=True)
        self.assertEqual(fa.deleted, set())
        self.assertEqual(self.logged, [])

    def test_refusals_send_nothing(self):
        fam = roberdye_family()
        fam["D"]["living"] = True
        fa = FakeTreeAncestry(fam)
        clicked = []
        with self.assertRaises(anc.AncError) as cm:
            self.run_op(fa, click=lambda *x: clicked.append(x), apply=True)
        self.assertIn("marked living", str(cm.exception))
        fam = roberdye_family()
        fam["123"] = _p("123", "Kept", facts=[_fact("1", "Birth", "1500")])
        with self.assertRaises(anc.AncError) as cm:
            self.run_op(FakeTreeAncestry(fam), pid="123", click=lambda *x: clicked.append(x), apply=True)
        self.assertIn("keep list", str(cm.exception))
        with self.assertRaises(anc.AncError):
            with mock.patch.object(anc, "click_delete_person", lambda *x: clicked.append(x)):
                anc.op_delete_person(FakeTreeAncestry(roberdye_family()), "D", keep_file=self.keep + ".nope",
                                     apply=True)
        self.assertEqual(clicked, [])
        self.assertEqual(self.logged, [])

    def test_person_gone_only_on_404(self):
        # seen live 2026-11-01: a page that exists can answer HTTP 500 for a while; that is not "gone"
        class A:
            def __init__(self, err=None, pid="5"):
                self.err, self.pid = err, pid

            def person_model(self, pid):
                if self.err:
                    raise anc.AncError(self.err)
                return {"personId": self.pid}
        self.assertTrue(anc.person_gone(A("HTTP 404 for /family-tree/person/tree/1/person/5/facts: <html>"), "5"))
        self.assertTrue(anc.person_gone(A(pid="6"), "5"))
        self.assertFalse(anc.person_gone(A(), "5"))
        for err in ("HTTP 500 for /family-tree/person/tree/1/person/5/facts: <html>", "HTTP 502 for x",
                    "person-data block not found", "rate limited by Ancestry (HTTP 429); wait and retry"):
            with self.assertRaises(anc.AncError, msg=err):
                anc.person_gone(A(err), "5")

    def test_apply_person_page_500_is_not_verified(self):
        fa = FakeTreeAncestry(roberdye_family())

        def server(a, pid):
            a.remove(pid)
            a.server_error.add(pid)
        fa.server_error = set()
        model = fa.person_model
        fa.person_model = lambda pid: (_ for _ in ()).throw(anc.AncError(f"HTTP 500 for {pid}")) \
            if pid in fa.server_error else model(pid)
        r = self.run_op(fa, click=fake_click(server), apply=True)
        self.assertFalse(r["verified"])
        self.assertTrue(any(p.startswith("cannot tell if the person is gone") for p in r["problems"]), r["problems"])


class TestSafety(unittest.TestCase):
    def test_strip_secrets(self):
        o = {"a": 1, "csrfToken": "x", "nested": [{"SubscriptionAccessToken": "0", "ok": 2}], "Cookie": "c"}
        self.assertEqual(anc.strip_secrets(o), {"a": 1, "nested": [{"ok": 2}]})

    def test_id_list(self):
        self.assertEqual(anc.id_list("1 2,3  4"), ["1", "2", "3", "4"])
        self.assertEqual(anc.id_list(None), [])


if __name__ == "__main__":
    unittest.main()
