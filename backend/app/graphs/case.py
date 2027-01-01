"""Graph B: one tick of a case. It runs from start to end and never waits for the city.

    load -> gather -> signals -> prepare -> assess -> gate -> explain -> dispatch -> close -> record
                ^                              |
                +---- up to 2 extra look-ups --+

A theft case and an unfreeze case share everything except how they gather, weigh and decide.
"""
from langgraph.graph import END, START, StateGraph

from app.graphs.context import Context
from app.graphs.nodes import theft, unfreeze
from app.graphs.nodes.closing import close
from app.graphs.nodes.dispatch import dispatch, prepare
from app.graphs.nodes.load import load
from app.graphs.nodes.record import explain, record
from app.graphs.nodes.state import Tick


def build(kind: str, saver):
    judge = theft if kind == "THEFT" else unfreeze
    graph = StateGraph(Tick, context_schema=Context)
    for name, node in (
        ("load", load), ("gather", judge.gather), ("signals", judge.signals), ("prepare", prepare),
        ("assess", judge.assess), ("gate", judge.gate), ("explain", explain), ("dispatch", dispatch), ("close", close),
        ("record", record),
    ):
        graph.add_node(name, node)
    graph.add_edge(START, "load")
    graph.add_edge("load", "gather")
    graph.add_edge("gather", "signals")
    graph.add_edge("signals", "prepare")
    graph.add_edge("prepare", "assess")
    if kind == "THEFT":
        graph.add_conditional_edges("assess", theft.wants_more, ["gather", "gate"])
    else:
        graph.add_edge("assess", "gate")
    graph.add_edge("gate", "explain")
    graph.add_edge("explain", "dispatch")
    graph.add_edge("dispatch", "close")
    graph.add_edge("close", "record")
    graph.add_edge("record", END)
    return graph.compile(checkpointer=saver)
