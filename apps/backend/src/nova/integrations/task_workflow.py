"""Sabit, bounded graph. Checkpoint, izin veya execution journal değildir."""
import os
import sqlite3
import time
from typing import TypedDict

# Ortamda tracing anahtarı olsa da bu yerel aşama dış telemetri açmaz.
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import StateGraph, START, END
from langgraph.types import interrupt, Command
from langgraph.errors import GraphRecursionError
from langsmith import tracing_context

from nova.domain.tasks import TaskError, TERMINAL


class WorkflowState(TypedDict, total=False):
    task_id: str
    plan_id: str
    done: bool


class TaskWorkflow:
    def __init__(self, execution, path):
        self.execution = execution
        self.connection = sqlite3.connect(path, check_same_thread=False)
        self.checkpointer = SqliteSaver(self.connection, serde=JsonPlusSerializer(
            pickle_fallback=False, allowed_json_modules=None, allowed_msgpack_modules=None))
        graph = StateGraph(WorkflowState)
        graph.add_node("validate", self.validate)
        graph.add_node("permission", self.permission)
        graph.add_node("await_approval", self.await_approval)
        graph.add_node("execute", self.execute)
        graph.add_node("record", self.record)
        graph.add_node("plan_select", self.plan_select)
        graph.add_conditional_edges(START,lambda s:'plan' if s.get('plan_id') else 'single',{'plan':'plan_select','single':'validate'})
        graph.add_conditional_edges('plan_select',lambda s:'done' if s.get('done') else 'child',{'done':END,'child':'validate'})
        graph.add_edge("validate", "permission")
        graph.add_conditional_edges("permission", self.route, {"stop": 'record', "approval": "await_approval", "execute": "execute"})
        graph.add_edge("await_approval", "execute")
        graph.add_edge("execute", "record")
        graph.add_conditional_edges('record',lambda s:'next' if s.get('plan_id') else 'end',{'next':'plan_select','end':END})
        self.graph = graph.compile(checkpointer=self.checkpointer)

    def status(self, task_id):
        with self.execution.store.transaction() as db:
            return self.execution.store.row(db, task_id)["status"]

    def budget(self, config):
        if time.monotonic() >= config["configurable"]["deadline"]:
            raise TaskError("WORKFLOW_TIMEOUT", "Görev süre sınırını aştı.")

    def validate(self, state, config):
        self.budget(config)
        with self.execution.store.transaction() as db:
            row = self.execution.store.row(db, state["task_id"])
            self.execution.check_session(row)
            self.execution.registry.validate(self.execution.action(row))
            if row["status"] == "queued":
                self.execution.store.transition(db, state["task_id"], "running", "validated")
        return {}

    def permission(self, state, config):
        self.budget(config)
        self.execution.prepare(state["task_id"])
        return {}

    def route(self, state):
        status = self.status(state["task_id"])
        return "stop" if status in TERMINAL else ("approval" if status == "awaiting_approval" else "execute")

    def await_approval(self, state, config):
        self.budget(config)
        interrupt({"task_id": state["task_id"], "simulated": True})
        self.budget(config)
        return {}

    def execute(self, state, config):
        self.budget(config)
        # Child gets the existing 5s ceiling; plan never extends native 3s timeout.
        deadline=config['configurable']['deadline']
        if state.get('plan_id'):deadline=min(deadline,time.monotonic()+5)
        self.execution.execute(state["task_id"], deadline)
        return {}

    def record(self, state, config):
        # Sonucun asıl kaydı ExecutionService transaction'ında zaten kalıcıdır.
        if state.get('plan_id'):
            config['configurable']['plan_controller'].recovery.record(state['plan_id'],state['task_id'])
        return {}

    def run(self, task_id, resume=False, max_steps=8, timeout=5):
        config = {"configurable": {"thread_id": task_id, "deadline": time.monotonic() + timeout},
                  "recursion_limit": max_steps, "callbacks": []}
        try:
            with tracing_context(enabled=False):
                self.graph.invoke(Command(resume=True) if resume else {"task_id": task_id}, config, durability="sync")
        except GraphRecursionError:
            raise TaskError("WORKFLOW_STEP_LIMIT", "Görev adım sınırını aştı.") from None

    def plan_select(self,state,config):
        controller=config['configurable']['plan_controller']
        tid=controller.select(state['plan_id'],config['configurable']['deadline'])
        return {'task_id':tid or '', 'done':tid is None}

    def run_plan(self,pid,controller,deadline):
        config={'configurable':{'thread_id':'plan:'+pid,'deadline':deadline,'plan_controller':controller},'recursion_limit':40,'callbacks':[]}
        with tracing_context(enabled=False):
            self.graph.invoke({'plan_id':pid,'done':False},config,durability='sync')

    def close(self):
        self.connection.close()
