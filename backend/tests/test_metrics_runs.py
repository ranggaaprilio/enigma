"""Epic 09: run-lifecycle and LLM metrics observed where runs execute (inline, Plan 13)."""

from __future__ import annotations

from prometheus_client import REGISTRY

from tests.run_fixtures import db_session, execute_run, seed_run

__all__ = ["db_session"]


def sample(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


async def test_a_finished_agent_run_is_counted_timed_and_costed(db_session):
    session, session_maker = db_session
    run = await seed_run(session)
    finished = sample("runs_finished_total", kind="agent", status="completed", reason="none")
    duration = sample("run_duration_seconds_count", kind="agent", status="completed")
    llm = sample("llm_request_seconds_count", provider="mock", model="mock-agent")
    ttft = sample("llm_time_to_first_token_seconds_count", provider="mock", model="mock-agent")
    tokens_in = sample("llm_tokens_total", provider="mock", model="mock-agent", kind="input")
    tokens_out = sample("llm_tokens_total", provider="mock", model="mock-agent", kind="output")

    assert await execute_run(session_maker, run.id) == "completed"

    await session.refresh(run)
    assert sample("runs_finished_total", kind="agent", status="completed", reason="none") == (
        finished + 1
    )
    assert sample("run_duration_seconds_count", kind="agent", status="completed") == duration + 1
    assert sample("llm_request_seconds_count", provider="mock", model="mock-agent") == llm + 1
    assert (
        sample("llm_time_to_first_token_seconds_count", provider="mock", model="mock-agent")
        == ttft + 1
    )
    assert (
        sample("llm_tokens_total", provider="mock", model="mock-agent", kind="input")
        == tokens_in + run.input_tokens
    )
    assert (
        sample("llm_tokens_total", provider="mock", model="mock-agent", kind="output")
        == tokens_out + run.output_tokens
    )


async def test_an_inline_run_observes_no_queue_wait(db_session):
    """Inline runs were never enqueued: the queue-wait and start-latency series stay put."""
    session, session_maker = db_session
    run = await seed_run(session)  # no enqueued_at
    queue_wait = sample("run_queue_wait_seconds_count", kind="agent")
    start = sample("run_start_latency_seconds_count", kind="agent")

    assert await execute_run(session_maker, run.id) == "completed"

    assert sample("run_queue_wait_seconds_count", kind="agent") == queue_wait
    assert sample("run_start_latency_seconds_count", kind="agent") == start
