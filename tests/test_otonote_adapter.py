import copy
import json
from pathlib import Path
import unittest

from adapters.otonote import InputError, _pairs, bind, convert, load

ROOT = Path(__file__).resolve().parents[1]


class OtoNoteAdapterTests(unittest.TestCase):
    def setUp(self):
        self.profile, self.raw = load(ROOT / "build/test/synthetic.json")

    def test_bound_snapshot_mutations_do_not_change_source_facts(self):
        report = convert(self.profile, self.raw)
        data = {"format":"nnnotes.deck-data/1", "provenance":{"region":"tw"}}
        raw = json.dumps(data).encode()
        import hashlib
        binding = {"serverId":"global-hmt", "sourceReleaseId":report["source"]["sourceReleaseId"],
                   "deckDataSha256":hashlib.sha256(raw).hexdigest(), "nnnotesRegion":"tw", "reviewNote":"test only"}
        bound = bind(report,data,raw,binding)
        bound["snapshot"]["eligible"]["members"][0]["level"] = 2
        bound["snapshot"]["player"]["characterRanks"]["coverage"] = "complete"
        self.assertEqual(bound["facts"],report["facts"])

    def test_actual_sample_preserves_every_field_and_pair_identity(self):
        result = convert(self.profile, self.raw)
        self.assertEqual(result["counts"], {"members": 52, "snaps": 55})
        for kind, prefix, source in [("members", "member-card-", "memberCardIds"),
                                      ("snaps", "support-card-", "supportCardIds")]:
            for card, row in zip(self.profile["inventory"][source], result["facts"]["eligible"][kind]):
                self.assertEqual(row["id"], int(card[len(prefix):]))
                original = self.profile["inventory"]["growth"][card]
                for key in ["level", "rank"] + (["awake", "gekisouSkillLevel"] if kind == "members" else []):
                    self.assertEqual(row[key], original[key])
                if kind == "members":
                    self.assertEqual(row["liveSkillLevel"], original["skillLevel"])
        player = result["facts"]["player"]
        self.assertEqual(player["vipRank"], self.profile["account"]["tgwCardRank"])
        self.assertEqual({str(v["id"]): v["value"] for v in player["characterRanks"]["values"]},
                         self.profile["account"]["characterRanks"])
        self.assertEqual({str(v["id"]): v["level"] for v in player["bandItemFacts"]["values"]},
                         self.profile["account"]["bandItems"])

    def test_missing_facts_never_become_initial_or_maximum_values(self):
        card = self.profile["inventory"]["memberCardIds"][0]
        self.profile["inventory"]["growth"][card].pop("level")
        result = convert(self.profile, self.raw)
        self.assertIsNone(result["facts"]["eligible"]["members"][0]["level"])
        for key in ["memory", "eventIds", "characterTotalRank"]:
            self.assertIsNone(result["facts"]["player"][key])
        self.assertEqual(result["facts"]["ownedFacts"]["memberCoverage"], "partial")
        self.assertIsNone(result["snapshot"])

    def test_reject_cross_server_duplicate_or_orphan_card(self):
        for change in ["server", "duplicate", "orphan"]:
            p = copy.deepcopy(self.profile)
            if change == "server": p["serverId"] = "global-en"
            if change == "duplicate": p["inventory"]["memberCardIds"].append(p["inventory"]["memberCardIds"][0])
            if change == "orphan": p["inventory"]["growth"]["member-card-999999"] = {"level": 1}
            with self.assertRaises(InputError): convert(p, self.raw)

    def test_reject_bool_float_negative_string_and_overflow_cultivation(self):
        card = self.profile["inventory"]["memberCardIds"][0]
        for bad in [True, 1.5, -1, "40", 1 << 40]:
            p = copy.deepcopy(self.profile)
            p["inventory"]["growth"][card]["level"] = bad
            with self.assertRaises(InputError): convert(p, self.raw)

    def test_exact_large_identity_and_duplicate_json_rejection(self):
        old = self.profile["inventory"]["memberCardIds"][0]
        new = "member-card-9007199254740993"
        self.profile["inventory"]["memberCardIds"][0] = new
        self.profile["inventory"]["growth"][new] = self.profile["inventory"]["growth"].pop(old)
        self.assertEqual(convert(self.profile, self.raw)["facts"]["eligible"]["members"][0]["id"], 9007199254740993)
        with self.assertRaises(InputError): json.loads('{"level":1,"level":2}', object_pairs_hook=_pairs)

    def test_zero_furniture_does_not_infer_unowned(self):
        self.profile["account"]["bandItems"]["501"] = 0
        row = convert(self.profile, self.raw)["facts"]["player"]["bandItemFacts"]["values"][0]
        self.assertIsNone(row["owned"])
        self.assertIsNone(row["level"])

    def test_ignores_credentials_and_rejects_unreviewed_growth_semantics(self):
        self.profile["password"] = "SHOULD-NOT-LEAK"
        self.profile["token"] = "SHOULD-NOT-LEAK"
        self.assertNotIn("SHOULD-NOT-LEAK", json.dumps(convert(self.profile, self.raw)))
        card = self.profile["inventory"]["memberCardIds"][0]
        self.profile["inventory"]["growth"][card]["performanceSkillLevel"] = 5
        with self.assertRaises(InputError): convert(self.profile, self.raw)

    def test_bind_requires_matching_release_region_and_exact_bytes(self):
        result = convert(self.profile, self.raw)
        data = {"format": "nnnotes.deck-data/1", "provenance": {"region": "tw"}}
        raw = json.dumps(data).encode()
        import hashlib
        binding = {"serverId": "global-hmt", "sourceReleaseId": result["source"]["sourceReleaseId"],
                   "deckDataSha256": hashlib.sha256(raw).hexdigest(), "nnnotesRegion": "tw",
                   "reviewNote": "synthetic envelope for binding guard test, no master certification"}
        bound = bind(result, data, raw, binding)
        self.assertEqual(bound["snapshot"]["datasetId"], binding["deckDataSha256"])
        for field in ["serverId", "sourceReleaseId", "deckDataSha256", "nnnotesRegion", "reviewNote"]:
            bad = {**binding, field: ""}
            with self.assertRaises(InputError): bind(result, data, raw, bad)
        with self.assertRaises(InputError): bind(result, data, raw + b"\n", binding)
        data["provenance"]["synthetic"] = True
        with self.assertRaises(InputError): bind(result, data, raw, binding)


if __name__ == "__main__":
    unittest.main()
