import agentgraph
from agentgraph.core import Orchestrator


def test_package_imports():
    assert agentgraph.__version__ == "0.2.0"
    assert agentgraph.Orchestrator is Orchestrator
