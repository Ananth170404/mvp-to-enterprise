"""The exception agent (Chapter 10): tools, the loop, guardrails, pauses for
people, and resuming after a crash. The model is FakeAgentModel (a checklist)
or a scripted fake; nothing here calls a real model."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.agent import runner, tools
from app.agent.model import FakeAgentModel, ModelTurn, calls_in
from app.models import AgentProposal, AgentRun, Invoice, utcnow
from tests.helpers import client_for, first, upload
from tests.test_flow import invoice_from


def _invoice(db, manifest, scenario):
    session, users = db
    return invoice_from(upload(client_for(users["clerk"]), first(manifest, scenario)), session)


def _run(db, inv, model, budgets=None, max_repeats=2):
    session, users = db
    run = runner.start_run(session, inv, users["clerk"].id, budgets=budgets, provider="fake", model="fake-agent")
    session.commit()
    status = runner.execute(run.id, inv.tenant_id, agent_model=model, max_repeats=max_repeats)
    session.expire_all()
    return session.get(AgentRun, run.id), status


def names(run):
    return [s.name for s in run.step_log if s.kind == "tool"]


# ---------------------------------------------------------------- tools


def test_tools_only_see_their_tenant(db, manifest):
    session, users = db
    inv = _invoice(db, manifest, "po_mismatch")
    other = users["other_tenant"]
    ctx = tools.ToolContext(session, other.tenant_id, inv.id)
    with pytest.raises(tools.ToolError, match="not found"):
        tools.call("get_invoice", ctx, {})
    assert tools.call("get_purchase_order", ctx, {"po_number": inv.po_number}) == {"found": False,
                                                                                    "po_number": inv.po_number}


def test_arguments_are_checked():
    tool = tools.TOOLS["get_purchase_order"]
    with pytest.raises(tools.ToolError, match="Missing"):
        tools.validate_args(tool, {})
    with pytest.raises(tools.ToolError, match="Unknown argument"):
        tools.validate_args(tool, {"po_number": "1", "tenant_id": "x"})
    with pytest.raises(tools.ToolError, match="one of"):
        tools.validate_args(tools.TOOLS["finish"], {"recommendation": "pay now", "summary": "x"})


def test_email_recipient_is_always_the_vendor_on_file(db, manifest):
    """There's no 'to' parameter to talk the agent into."""
    assert "to" not in tools.TOOLS["propose_vendor_email"].parameters["properties"]
    session, _ = db
    inv = _invoice(db, manifest, "arithmetic")
    run = runner.start_run(session, inv, None, provider="fake", model="fake-agent")
    ctx = tools.ToolContext(session, inv.tenant_id, inv.id, run.id, "call-1")
    out = tools.call("propose_vendor_email", ctx, {"subject": "s", "body": "b"})
    proposal = session.get(AgentProposal, out["proposal_id"])
    assert proposal.payload["to"].startswith("accounts@") and proposal.payload["to"].endswith(".example")
    # Replaying the same call (a resumed run) gives the same proposal, not a second one.
    assert tools.call("propose_vendor_email", ctx, {"subject": "s", "body": "b"})["proposal_id"] == proposal.id


# ---------------------------------------------------------------- runs


def test_checklist_agent_investigates_and_recommends(db, manifest):
    inv = _invoice(db, manifest, "po_mismatch")
    run, status = _run(db, inv, FakeAgentModel())
    assert status == "succeeded"
    assert names(run)[:2] == ["get_invoice", "get_purchase_order"] and names(run)[-1] == "finish"
    assert run.outcome["recommendation"] == "hold"
    assert run.steps == 3 and run.attempts == 1


def test_a_proposal_pauses_the_run_until_a_person_decides(db, manifest):
    session, users = db
    inv = _invoice(db, manifest, "arithmetic")
    run, status = _run(db, inv, FakeAgentModel())
    assert status == "waiting_for_approval" and run.pending
    proposal = run.proposals[0]
    assert proposal.kind == "vendor_email" and proposal.status == "pending"

    with pytest.raises(runner.DecisionError, match="Only approvers"):
        runner.decide(session, proposal, users["clerk"].id, False, approve=True)
    session.rollback()
    run = session.get(AgentRun, run.id)
    assert runner.decide(session, run.proposals[0], users["approver"].id, True, approve=True, note="ok")
    assert session.get(AgentRun, run.id).status == "queued"

    assert runner.execute(run.id, inv.tenant_id, agent_model=FakeAgentModel()) == "succeeded"
    session.expire_all()
    run = session.get(AgentRun, run.id)
    decision = next(s for s in run.step_log if s.kind == "decision")
    assert decision.result["decision"] == "approved"
    assert run.outcome["recommendation"] == "hold"
    # The model saw the decision as the tool's result.
    responses = [p["function_response"] for h in run.history for p in h["parts"] if "function_response" in p]
    assert any(r["name"] == "propose_vendor_email" and r["response"]["result"]["decision"] == "approved"
               for r in responses)


def test_an_approved_correction_is_applied_and_checked(db, manifest):
    session, users = db
    inv = _invoice(db, manifest, "clean")
    script = [[("propose_field_correction", {"field": "invoice_number", "value": "FIXED-1", "evidence": "printed"})],
              [("finish", {"recommendation": "approve", "summary": "fixed"})]]
    run, status = _run(db, inv, FakeAgentModel(script=script))
    assert status == "waiting_for_approval"
    runner.decide(session, run.proposals[0], users["clerk"].id, False, approve=True)
    session.expire_all()
    assert session.get(Invoice, inv.id).invoice_number == "FIXED-1"
    assert runner.execute(run.id, inv.tenant_id, agent_model=FakeAgentModel(script=script)) == "succeeded"


def test_a_rejected_correction_changes_nothing(db, manifest):
    session, users = db
    inv = _invoice(db, manifest, "clean")
    before = inv.invoice_number
    script = [[("propose_field_correction", {"field": "invoice_number", "value": "X", "evidence": "?"})]]
    run, _ = _run(db, inv, FakeAgentModel(script=script))
    runner.decide(session, run.proposals[0], users["clerk"].id, False, approve=False, note="wrong")
    session.expire_all()
    assert session.get(Invoice, inv.id).invoice_number == before


# ---------------------------------------------------------------- guardrails


def test_loops_are_refused_then_stopped(db, manifest):
    inv = _invoice(db, manifest, "clean")
    run, status = _run(db, inv, FakeAgentModel(script=[[("get_invoice", {})]] * 6))
    assert status == "stopped" and "Loop" in run.stop_reason
    kinds = [(s.kind, s.name) for s in run.step_log if s.kind != "model"]
    assert kinds == [("tool", "get_invoice"), ("tool", "get_invoice"), ("guardrail", "repeat_refused"),
                     ("guardrail", "loop_detected")]


def test_step_budget(db, manifest):
    inv = _invoice(db, manifest, "clean")
    script = [[("find_vendor", {"name": f"v{i}"})] for i in range(10)]
    run, status = _run(db, inv, FakeAgentModel(script=script), budgets=runner.Budgets(3, Decimal("1"), 60))
    assert status == "stopped" and "Step budget" in run.stop_reason and run.steps == 3


class Pricey(FakeAgentModel):
    def next_turn(self, system, history, tool_list):
        turn = super().next_turn(system, history, tool_list)
        turn.cost_usd = Decimal("0.03")
        return turn


def test_cost_budget(db, manifest):
    inv = _invoice(db, manifest, "clean")
    script = [[("find_vendor", {"name": f"v{i}"})] for i in range(10)]
    run, status = _run(db, inv, Pricey(script=script), budgets=runner.Budgets(12, Decimal("0.05"), 60))
    assert status == "stopped" and "Cost budget" in run.stop_reason and run.steps == 2


def test_unknown_tools_and_bad_arguments_go_back_to_the_model(db, manifest):
    inv = _invoice(db, manifest, "clean")
    script = [[("delete_everything", {}), ("get_purchase_order", {})],
              [("finish", {"recommendation": "hold", "summary": "x"})]]
    run, status = _run(db, inv, FakeAgentModel(script=script))
    assert status == "succeeded"
    errors = [s.result["error"] for s in run.step_log if s.status == "error"]
    assert "no tool called 'delete_everything'" in errors[0] and "Missing required argument" in errors[1]


def test_a_model_that_stops_talking_gets_a_hold(db, manifest):
    inv = _invoice(db, manifest, "clean")
    run, status = _run(db, inv, FakeAgentModel(script=["I think it's fine."]))
    assert status == "succeeded" and run.outcome["recommendation"] == "hold"


def test_a_person_can_stop_a_waiting_run(db, manifest):
    session, users = db
    inv = _invoice(db, manifest, "arithmetic")
    run, _ = _run(db, inv, FakeAgentModel())
    runner.stop(session, run, users["clerk"].id)
    assert session.get(AgentRun, run.id).status == "stopped"
    assert runner.execute(run.id, inv.tenant_id, agent_model=FakeAgentModel()) == "stopped"


# ---------------------------------------------------------------- crashes


class CrashOnce(FakeAgentModel):
    """Dies (like a killed worker) the first time it's asked for turn `at`."""

    def __init__(self, at, **kw):
        super().__init__(**kw)
        self.at, self.crashed, self.calls = at, False, 0

    def next_turn(self, system, history, tool_list):
        self.calls += 1
        if sum(1 for h in history if h["role"] == "model") == self.at and not self.crashed:
            self.crashed = True
            raise KeyboardInterrupt("worker killed")
        return super().next_turn(system, history, tool_list)


def test_a_crashed_run_resumes_from_its_last_checkpoint(db, manifest):
    session, _ = db
    inv = _invoice(db, manifest, "po_mismatch")
    model = CrashOnce(at=1)
    run = runner.start_run(session, inv, None, provider="fake", model="fake-agent")
    session.commit()
    with pytest.raises(KeyboardInterrupt):
        runner.execute(run.id, inv.tenant_id, agent_model=model)
    session.expire_all()
    run = session.get(AgentRun, run.id)
    assert run.status == "running" and run.steps == 1 and names(run) == ["get_invoice"]

    # Redelivered while the dead worker's lease still looks alive: not yet.
    runner.WORKER, saved = "another-worker:1", runner.WORKER
    try:
        with pytest.raises(runner.RunBusy):
            runner.execute(run.id, inv.tenant_id, attempt=2, agent_model=model)
        run.lease_until = utcnow() - timedelta(seconds=1)
        session.commit()
        assert runner.execute(run.id, inv.tenant_id, attempt=2, agent_model=model) == "succeeded"
    finally:
        runner.WORKER = saved
    session.expire_all()
    run = session.get(AgentRun, run.id)
    assert run.attempts == 2 and names(run).count("get_invoice") == 1  # nothing done twice
    assert run.outcome["recommendation"] == "hold"


def test_resume_between_the_checkpoints_runs_the_tools_without_asking_the_model_again(db, manifest):
    """A crash after the model answered but before its tools ran."""
    session, _ = db
    inv = _invoice(db, manifest, "clean")
    run = runner.start_run(session, inv, None, provider="fake", model="fake-agent")
    turn = FakeAgentModel().next_turn("", run.history, [])
    run.history = [*run.history, turn.content]
    run.steps, run.status = 1, "running"
    session.commit()

    class NoFirstTurn(FakeAgentModel):
        def next_turn(self, system, history, tool_list):
            assert any(h["role"] == "model" for h in history[:2]), "asked the model for a turn it already gave"
            return super().next_turn(system, history, tool_list)

    assert runner.execute(run.id, inv.tenant_id, attempt=2, agent_model=NoFirstTurn()) == "succeeded"
    session.expire_all()
    assert names(session.get(AgentRun, run.id))[0] == "get_invoice"


# ---------------------------------------------------------------- the web


def test_start_from_the_invoice_page_and_see_the_trace(db, manifest):
    session, users = db
    client = client_for(users["clerk"])
    inv = _invoice(db, manifest, "po_mismatch")
    r = client.post(f"/invoices/{inv.id}/agent", follow_redirects=False)
    assert r.status_code == 303 and "/agent-runs/" in r.headers["location"]
    page = client.get(r.headers["location"])
    assert page.status_code == 200 and "Recommendation: hold" in page.text and "get_purchase_order" in page.text
    # Other tenants can't see it.
    assert client_for(users["other_tenant"]).get(r.headers["location"]).status_code == 404
    run = session.scalar(select(AgentRun).where(AgentRun.invoice_id == inv.id))
    assert run.via == "web" and calls_in(run.history[1])


def test_model_turn_shape():
    turn = FakeAgentModel(script=[[("get_invoice", {})]]).next_turn("", [{"role": "user", "parts": []}], [])
    assert isinstance(turn, ModelTurn) and turn.calls[0].name == "get_invoice"


def test_approve_is_refused_while_error_flags_remain(db, manifest):
    inv = _invoice(db, manifest, "po_mismatch")
    script = [[("finish", {"recommendation": "approve", "summary": "looks fine"})],
              [("finish", {"recommendation": "hold", "summary": "PO differs"})]]
    run, status = _run(db, inv, FakeAgentModel(script=script))
    assert status == "succeeded" and run.outcome["recommendation"] == "hold"
    refused = next(s for s in run.step_log if s.name == "finish" and s.status == "error")
    assert "still has error flags" in refused.result["error"]
