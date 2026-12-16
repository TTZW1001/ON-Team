"""No guessed ownership, no writes to original facts, friendly first-use errors."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch
from local_app.data import Catalog, ROOT
from local_app.onboarding import read_profile,item_questions,apply_items,other_issues,SetupError,explain

class FirstUseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog=Catalog();cls.raw=(ROOT/"build/test/synthetic.json").read_text(encoding="utf-8-sig")
        # The desktop never ships the P1 exact-source personal confirmations.
        with patch("local_app.data.P1",ROOT/"build/test/p4/no-personal-confirmation"):
            cls.report,_=cls.catalog.prepare(cls.raw.encode(),False)
    def answers(self):
        return [{"id":item["id"],"owned":False,"level":None} for group in item_questions(self.report,self.catalog) for item in group["items"]]
    def test_wrong_file_rejected_before_download_with_plain_language(self):
        for raw in ['not json','{}','{"format":"otonote-personal-growth","schemaVersion":1,"serverId":"jp"}']:
            with self.assertRaises(SetupError) as result:read_profile(raw)
            self.assertNotIn("schema",str(result.exception));self.assertNotIn("P0",str(result.exception))
    def test_real_profile_and_no_automatic_unowned_answers(self):
        self.assertEqual(read_profile(self.raw),self.raw.encode())
        groups=item_questions(self.report,self.catalog)
        self.assertEqual(len(groups),4);self.assertEqual(sum(len(g["items"]) for g in groups),20)
        self.assertTrue(all(item["levels"] for g in groups for item in g["items"]))
        with self.assertRaises(SetupError):apply_items(self.report,self.catalog,[])
    def test_explicit_answers_preserve_original_facts_and_source(self):
        before=copy.deepcopy(self.report);result=apply_items(self.report,self.catalog,self.answers())
        self.assertEqual(self.report,before);self.assertEqual(result["facts"],before["facts"])
        self.assertEqual(result["source"],before["source"]);self.assertEqual(result["snapshot"]["player"]["bandItemFacts"]["coverage"],"complete")
        self.assertEqual(len(result["manualFacts"]["bandItemResponses"]),20)
    def test_owned_requires_actual_allowed_integer_level(self):
        for level in [None,True,9999]:
            answers=self.answers();answers[0].update(owned=True,level=level)
            with self.assertRaises(SetupError):apply_items(self.report,self.catalog,answers)
        answers=self.answers();answers[0].update(owned=True,level=1)
        result=apply_items(self.report,self.catalog,answers)
        self.assertIn(answers[0],result["snapshot"]["player"]["bandItemFacts"]["values"])
    def test_duplicate_and_known_item_override_are_rejected(self):
        for identity in [self.answers()[0]["id"],501]:
            answers=self.answers();answers[1]["id"]=identity
            with self.assertRaises(SetupError):apply_items(self.report,self.catalog,answers)
    def test_recorded_zero_is_still_a_question(self):
        report=copy.deepcopy(self.report);report["snapshot"]["player"]["bandItemFacts"]["values"][0].update(owned=None,level=None)
        self.assertEqual(sum(len(g["items"]) for g in item_questions(report,self.catalog)),21)
    def test_missing_growth_explained_without_raw_paths(self):
        issues=other_issues({"missing":[{"path":"eligible.members[1].level"},{"path":"player.vipRank"},{"path":"player.bandItemFacts.coverage"}],"errors":[]})
        self.assertEqual(len(issues),2);self.assertIn("TGW",issues[1]);self.assertNotIn("eligible",str(issues))
    def test_network_and_integrity_errors_do_not_leak_details(self):
        for error in [OSError("private folder secret-token"),ValueError("摘要 PRIVATE-INTERNAL")]:
            message=explain(error,"begin");self.assertNotIn("PRIVATE",message);self.assertNotIn("secret",message)

if __name__=="__main__":unittest.main()
