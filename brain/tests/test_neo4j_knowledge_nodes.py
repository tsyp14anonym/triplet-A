"""With the vectors in Qdrant (the default) Neo4j still holds the knowledge items a decision cites, so "why was this unit sent?" resolves in the graph.

No Neo4j is needed: the mirror only queues its statements, and this one keeps them. `tests/test_neo4j.py` runs the same thing against a real database.
"""

from brain.citygraph.neo4j import MirroredGraphStore, Neo4jMirror
from brain.config import ModelsConfig
from brain.scenario import inproc_partners, load_scenario, run_scenario

MODELS = ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}})


class Keeper(Neo4jMirror):
    def __init__(self):
        super().__init__("bolt://nowhere", "neo4j", "x", "neo4j", "run-1")
        self.statements: list[tuple[str, dict]] = []

    def write(self, cypher, **params):
        self.statements.append((cypher, params))


async def test_the_items_a_decision_cites_are_nodes_in_the_graph_and_written_before_the_decision():
    keeper = Keeper()

    result = await run_scenario(load_scenario("t14"), inproc_partners(), models=MODELS, speed=0, timeout_s=60, store=MirroredGraphStore(keeper))

    assert result.passed
    rows = {row["id"]: row for cypher, p in keeper.statements if "MERGE (k:Knowledge" in cypher for row in p["rows"]}
    assert {"POL-001", "POL-PB-002"} <= set(rows)                            # a reflex rule and a playbook item, both cited by t14's decisions
    assert rows["POL-PB-002"]["kind"] == "playbook" and rows["POL-PB-002"]["title"] and "crime" in rows["POL-PB-002"]["applies_to"]
    assert "embedding" not in rows["POL-PB-002"]                              # the vectors stay where the knowledge base keeps them
    first_item = next(i for i, (c, _) in enumerate(keeper.statements) if "MERGE (k:Knowledge" in c)
    first_citation = next(i for i, (c, _) in enumerate(keeper.statements) if "(n:Knowledge {id: k})" in c)
    assert first_item < first_citation                                        # a citation matches a node, so the node must be there first
