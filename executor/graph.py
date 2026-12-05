from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy
from agent import ModelUnavailable
from common import CONFIG
from executor import nodes
from executor.context import Context
from executor.state import State

FLEET = CONFIG.fleet

def worth_retrying(error):
    return isinstance(error, ModelUnavailable) and error.transient

def build_graph(checkpointer=None):
    builder = StateGraph(State, context_schema=Context)
    builder.add_node("run_crawler", nodes.run_crawler)
    builder.add_node("build_plan", nodes.build_plan)  # goes on to decompose_plan, or to build_report with no plan
    builder.add_node("decompose_plan", nodes.decompose_plan)
    builder.add_node("run_static_tools", nodes.run_static_tools,
                     retry_policy=RetryPolicy(max_attempts=FLEET.model_attempts,
                                              initial_interval=FLEET.model_retry_wait_s, retry_on=worth_retrying))
    builder.add_node("split_into_parts", nodes.split_into_parts)
    builder.add_node("run_sub_agent", nodes.run_sub_agent,
                     retry_policy=RetryPolicy(max_attempts=FLEET.model_attempts,
                                              initial_interval=FLEET.model_retry_wait_s, retry_on=worth_retrying))
    builder.add_node("build_report", nodes.build_report)
    builder.add_edge(START, "run_crawler")
    builder.add_edge("run_crawler", "build_plan")
    builder.add_edge("decompose_plan", "run_static_tools")
    builder.add_conditional_edges("split_into_parts", nodes.fan_out, ["run_sub_agent", "build_report"])
    builder.add_edge("run_sub_agent", "build_report")  # once every branch has finished
    builder.add_edge("build_report", END)
    return builder.compile(checkpointer=checkpointer)
