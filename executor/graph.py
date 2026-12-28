from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy
from agent import ModelUnavailable
from common import CONFIG
from executor import nodes
from executor.context import Context
from executor.state import State

FLEET = CONFIG.fleet
RECURSION_LIMIT = 10 + 6 * len(FLEET.agents)

def worth_retrying(error):
    return isinstance(error, ModelUnavailable) and error.transient

def build_graph(checkpointer=None):
    builder = StateGraph(State, context_schema=Context)
    builder.add_node("run_crawler", nodes.run_crawler)
    builder.add_node("build_plan", nodes.build_plan)  # goes on to start_turn, or to build_report with no plan
    builder.add_node("start_turn", nodes.start_turn)  # the next agent's tool runs or parts, or the report
    builder.add_node("call_static_tool", nodes.call_static_tool,
                     retry_policy=RetryPolicy(max_attempts=FLEET.model_attempts,
                                              initial_interval=FLEET.model_retry_wait_s, retry_on=worth_retrying))
    builder.add_node("after_static_tools", nodes.after_static_tools)  # to split_into_parts, or build_report if stopped
    builder.add_node("split_into_parts", nodes.split_into_parts)
    builder.add_node("run_sub_agent", nodes.run_sub_agent,
                     retry_policy=RetryPolicy(max_attempts=FLEET.model_attempts,
                                              initial_interval=FLEET.model_retry_wait_s, retry_on=worth_retrying))
    builder.add_node("end_turn", nodes.end_turn)
    builder.add_node("build_report", nodes.build_report)
    builder.add_node("write_summary", nodes.write_summary,
                     retry_policy=RetryPolicy(max_attempts=FLEET.model_attempts,
                                              initial_interval=FLEET.model_retry_wait_s, retry_on=worth_retrying))
    builder.add_edge(START, "run_crawler")
    builder.add_edge("run_crawler", "build_plan")
    builder.add_edge("call_static_tool", "after_static_tools")  # once every branch has finished
    builder.add_conditional_edges("split_into_parts", nodes.fan_out, ["run_sub_agent", "end_turn"])
    builder.add_edge("run_sub_agent", "end_turn")  # once every branch has finished
    builder.add_edge("end_turn", "start_turn")
    builder.add_edge("build_report", "write_summary")
    builder.add_edge("write_summary", END)
    return builder.compile(checkpointer=checkpointer)
