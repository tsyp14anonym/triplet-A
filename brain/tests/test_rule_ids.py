"""A rule id is the citation in every explanation, so two rules must not share one."""

from collections import Counter

from brain.departments import discover_manifests, load_rules


def test_rule_ids_are_unique_across_every_pack_and_the_flood_unit_rules():
    rules = [r for m in discover_manifests()[0].values() if m.reflex_rules for r in load_rules(m.reflex_rules, m.code)]
    rules += load_rules("disaster_units.yaml", "DISASTER")

    assert [i for i, n in Counter(r.id for r in rules).items() if n > 1] == []
