from langgraph.graph import END, START, StateGraph
from executor import nodes
from executor.context import Context
from executor.state import State

def build_graph(checkpointer=None):
    builder = StateGraph(State, context_schema=Context)
    builder.add_node("build_plan", nodes.build_plan)  # goes on to run_crawler, or to build_report with no plan
    builder.add_node("run_crawler", nodes.run_crawler)
    builder.add_node("decompose_plan", nodes.decompose_plan)
    builder.add_node("run_deterministic_tools", nodes.run_deterministic_tools)
    builder.add_node("run_sub_agent", nodes.run_sub_agent)
    builder.add_node("build_report", nodes.build_report)
    builder.add_edge(START, "build_plan")
    builder.add_edge("run_crawler", "decompose_plan")
    builder.add_edge("decompose_plan", "run_deterministic_tools")
    builder.add_conditional_edges("run_deterministic_tools", nodes.fan_out, ["run_sub_agent", "build_report"])
    builder.add_edge("run_sub_agent", "build_report")  # once every branch has finished
    builder.add_edge("build_report", END)
    return builder.compile(checkpointer=checkpointer)
