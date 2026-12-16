"""Lossless fact mapping, deliberately refusing to invent missing cultivation.

The output is an import report, NOT an engine roster with default player bonuses.
Only a separately reviewed dataset binding can produce a strict engine snapshot.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

I64_MAX = (1 << 63) - 1
I32_MAX = (1 << 31) - 1


class InputError(ValueError):
    pass


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError("duplicate JSON key")
        result[key] = value
    return result


def load(path):
    raw = Path(path).read_bytes()
    if len(raw) > 16 * 1024 * 1024:
        raise InputError("input exceeds 16 MiB")
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(InputError("nonfinite JSON"))), raw


def obj(value, path):
    if not isinstance(value, dict):
        raise InputError(f"{path}: object required")
    return value


def integer(value, path, maximum=I32_MAX):
    if type(value) is not int or not 1 <= value <= maximum:
        raise InputError(f"{path}: positive integer required")
    return value


def fact(value, path):
    return None if value is None else integer(value, path)


def identity(value, prefix=""):
    if not isinstance(value, str) or not re.fullmatch(re.escape(prefix) + r"[1-9][0-9]*", value):
        raise InputError("invalid canonical ID")
    return integer(int(value[len(prefix):]), "ID", I64_MAX)


def convert(profile, source_bytes):
    obj(profile, "root")
    if profile.get("format") != "otonote-personal-growth" or type(profile.get("schemaVersion")) is not int or profile["schemaVersion"] != 1:
        raise InputError("expected otonote-personal-growth version 1")
    # Only this route has been researched. Other global servers need their own binding review.
    if (profile.get("region"), profile.get("serverId")) != ("global", "global-hmt"):
        raise InputError("P0 supports only verified global/global-hmt mapping")
    inv, account = obj(profile.get("inventory"), "inventory"), obj(profile.get("account"), "account")
    if type(inv.get("schemaVersion")) is not int or inv["schemaVersion"] != 1:
        raise InputError("unsupported inventory version")
    release = inv.get("sourceReleaseId")
    if not isinstance(release, str) or not release:
        raise InputError("sourceReleaseId required")
    growth = obj(inv.get("growth"), "inventory.growth")
    eligible, ownership, referenced = {}, {}, set()
    missing = []
    for kind, source, prefix, target in [
        ("members", "memberCardIds", "member-card-", "memberIds"),
        ("snaps", "supportCardIds", "support-card-", "snapIds"),
    ]:
        ids = inv.get(source)
        if not isinstance(ids, list) or len(ids) > 10000:
            raise InputError(f"inventory.{source}: bounded array required")
        if len(set(ids)) != len(ids):
            raise InputError("duplicate card ID")
        ownership[target], eligible[kind] = [], []
        for card in ids:
            card_id = identity(card, prefix)
            ownership[target].append(card_id)
            referenced.add(card)
            row = obj(growth.get(card, {}), "growth record")
            mappings = {"level": "level", "rank": "rank"}
            if kind == "members":
                mappings.update(awake="awake", liveSkillLevel="skillLevel", gekisouSkillLevel="gekisouSkillLevel")
            unknown = set(row) - set(mappings.values())
            if unknown:
                raise InputError("unreviewed card growth field")
            out = {"id": card_id, "exp": None}
            for engine_key, source_key in mappings.items():
                out[engine_key] = fact(row.get(source_key), "growth." + source_key)
                if out[engine_key] is None:
                    missing.append(f"eligible.{kind}[{len(eligible[kind])}].{engine_key}")
            eligible[kind].append(out)
    if set(growth) - referenced:
        raise InputError("orphan growth record is not an owned card")
    if set(account) - {"bandItems", "characterRanks", "tgwCardRank"}:
        raise InputError("unreviewed account field (including aggregate bandItemTotals)")

    def values(name, items=False):
        source = obj(account.get(name, {}), "account." + name)
        if len(source) > 10000:
            raise InputError("too many account facts")
        out = []
        for key, value in source.items():
            item_id = identity(key)
            # A stored zero is not evidence of ownership and cannot silently become owned=false.
            if items and value == 0 and type(value) is int:
                out.append({"id": item_id, "owned": None, "level": None})
                missing.append(f"player.bandItemFacts.values[{len(out)-1}].owned")
            elif items:
                out.append({"id": item_id, "owned": True, "level": integer(value, name)})
            else:
                out.append({"id": item_id, "value": integer(value, name)})
        return out

    ownership.update(memberCoverage="partial", snapCoverage="partial")
    player = {
        "characterRanks": {"coverage": "partial", "values": values("characterRanks")},
        "characterTotalRank": None,
        "vipRank": fact(account.get("tgwCardRank"), "account.tgwCardRank"),
        "bandItems": None,
        "bandItemFacts": {"coverage": "partial", "values": values("bandItems", True)},
        "memory": None,
        "eventIds": None,
    }
    missing += ["ownedFacts.memberCoverage", "ownedFacts.snapCoverage", "player.characterRanks.coverage",
                "player.characterTotalRank", "player.bandItemFacts.coverage", "player.memory", "player.eventIds"]
    if player["vipRank"] is None:
        missing.append("player.vipRank")
    # No default levels, ranks, VIP, memory unlocks or active events.
    facts = {"format": "ournotes.owned-snapshot/1", "datasetId": "unbound:P0-not-for-calculation",
             "revision": hashlib.sha256(source_bytes).hexdigest(), "ownedFacts": ownership,
             "eligible": eligible, "player": player, "assumptions": []}
    return {"format": "ournotes-team-up.import-report/1", "status": "needsDatasetAndFacts",
            "source": {"format": profile["format"], "region": profile["region"], "serverId": profile["serverId"],
                       "sourceReleaseId": release, "sha256": facts["revision"]},
            "counts": {"members": len(eligible["members"]), "snaps": len(eligible["snaps"])},
            "unresolved": missing, "facts": facts, "snapshot": None}


def bind(report, data, raw_data, binding):
    """Bind only a reviewed release/server/hash tuple. No claim of data authenticity."""
    digest = hashlib.sha256(raw_data).hexdigest()
    if data.get("format") != "nnnotes.deck-data/1":
        raise InputError("expected canonical nnnotes.deck-data/1")
    expected = {"serverId": report["source"]["serverId"], "sourceReleaseId": report["source"]["sourceReleaseId"],
                "deckDataSha256": digest, "nnnotesRegion": "tw"}
    if any(binding.get(k) != v for k, v in expected.items()) or not isinstance(binding.get("reviewNote"), str) or not binding["reviewNote"].strip():
        raise InputError("reviewed release/server/dataset binding required")
    if data.get("provenance", {}).get("region") != "tw" or data.get("provenance", {}).get("synthetic"):
        raise InputError("real HMT input requires matching nonsynthetic TW provenance")
    result = json.loads(json.dumps(report))
    result["snapshot"] = json.loads(json.dumps(result["facts"]))
    result["snapshot"]["datasetId"] = digest
    result["status"] = "boundNeedsCoreResolution"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--data", type=Path)
    parser.add_argument("--binding", type=Path)
    args = parser.parse_args()
    try:
        profile, raw = load(args.input)
        result = convert(profile, raw)
        if args.data or args.binding:
            if not (args.data and args.binding):
                raise InputError("--data and --binding must be supplied together")
            data, data_raw = load(args.data)
            binding, _ = load(args.binding)
            result = bind(result, data, data_raw, obj(binding, "binding"))
        # Exclusive output protects previous imports. Never copies arbitrary source/account fields.
        with args.out.open("x", encoding="utf-8", newline="\n") as output:
            json.dump(result, output, ensure_ascii=False, indent=2)
            output.write("\n")
        print(json.dumps({"status": result["status"], "counts": result["counts"],
                          "unresolvedCount": len(result["unresolved"])}, ensure_ascii=False))
    except (InputError, OSError, ValueError, TypeError) as exc:
        parser.exit(2, f"Import rejected ({type(exc).__name__}); input values are not logged.\n")


if __name__ == "__main__":
    main()
