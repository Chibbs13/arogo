"""Acceptance evidence must verify effects, not merely repeat a model's claim."""

import asyncio
import importlib
import json
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest


@pytest.fixture
def benchmark(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    return importlib.import_module("benchmark_tools")


def outcome(data, receipt_status="succeeded"):
    return {
        "response": "The result is 338350 and all tests passed.",
        "run": {
            "tool_receipts": [
                {
                    "tool": "execution_run",
                    "status": receipt_status,
                    "result": json.dumps({"data": data}),
                }
            ]
        },
    }


@pytest.mark.parametrize(
    "receipt_status,status,code",
    [("failed", "succeeded", 0), ("succeeded", "failed", 1), ("succeeded", "failed", 0)],
)
def test_failed_execution_cannot_pass_from_printed_answer(benchmark, receipt_status, status, code):
    value = outcome({"status": status, "return_code": code, "output": "338350"}, receipt_status)
    assert not benchmark.successful_executions(value)


def test_real_execution_output_is_required_even_when_model_claims_success(benchmark):
    value = outcome({"status": "succeeded", "return_code": 0, "output": "wrong answer"})
    checks = benchmark.verify_outcome("python_computation", value, Path("unused"))
    assert not all(checks.values())
    value["run"]["tool_receipts"][0]["result"] = json.dumps(
        {"data": {"status": "succeeded", "return_code": 0, "output": "338350\n"}}
    )
    assert all(benchmark.verify_outcome("python_computation", value, Path("unused")).values())


def test_altered_test_cannot_verify_a_software_repair(benchmark, tmp_path):
    (tmp_path / "bug.py").write_text("def add(a, b):\n    return a + b\n")
    (tmp_path / "test_bug.py").write_text("# the test was removed\n")
    value = outcome({"status": "succeeded", "return_code": 0, "output": "Ran 1 test\nOK\n"})
    value["run"]["tool_receipts"].append(
        {"tool": "file_edit", "status": "succeeded", "result": "{}"}
    )
    checks = benchmark.verify_outcome("repair_and_test", value, tmp_path)
    assert not all(checks.values())
    assert checks["test_fixture_unchanged"] is False


def test_create_and_edit_needs_the_actual_file_and_its_actual_digest(benchmark, tmp_path):
    import hashlib

    receipts = [
        {"tool": name, "status": "succeeded", "result": "{}"}
        for name in ("file_create", "file_edit")
    ]
    real = hashlib.sha256(b"Hello Venus.").hexdigest()

    def check(content, response):
        (tmp_path / "greeting.txt").write_bytes(content)
        value = {"response": response, "run": {"tool_receipts": receipts}}
        return benchmark.verify_outcome("create_and_edit", value, tmp_path)

    assert all(check(b"Hello Venus.", f"Final sha256: {real}").values())
    assert not check(b"Hello Venus.", "Final sha256: " + "0" * 64)["reported_actual_digest"]
    wrong = check(b"Hello Mars.", f"Final sha256: {real}")
    assert not wrong["actual_file"] and not wrong["reported_actual_digest"]


@pytest.fixture
def api_harness(benchmark, monkeypatch):
    from fastapi.testclient import TestClient
    from test_engine import Scripted, response

    from arogo.api import create_app
    from arogo.architect import master_config

    provider = Scripted(lambda r: response(r, text="I read the document: reed-482."))
    provider.capabilities = replace(provider.capabilities, inference=True)
    real_client = benchmark.httpx.AsyncClient
    requests = []

    @contextmanager
    def application(path, port, model):
        app = create_app(
            path, providers={"ollama": provider}, master=master_config("ollama", model)
        )

        @app.middleware("http")
        async def observe(request, call_next):
            result = await call_next(request)
            requests.append((request.method, request.url.path, result.status_code))
            return result

        with TestClient(app, base_url="http://127.0.0.1"):

            async def unavailable():
                return {"available": False, "reason": "Test kernel isolation is unavailable."}

            monkeypatch.setattr(app.state.execution, "verify", unavailable)
            monkeypatch.setattr(
                benchmark.httpx,
                "AsyncClient",
                lambda **kwargs: real_client(
                    transport=benchmark.httpx.ASGITransport(app=app), **kwargs
                ),
            )
            yield

    monkeypatch.setattr(benchmark, "server", application)
    return requests


@pytest.mark.parametrize("interrupt", [False, True])
def test_api_harness_records_approval_and_rejects_model_only_claim(
    benchmark, api_harness, tmp_path, monkeypatch, interrupt
):
    path = tmp_path / "evidence.json"
    if interrupt:
        original = benchmark.save_report

        def checkpoint(report, path):
            original(report, path)
            if report["tasks"]:
                raise KeyboardInterrupt("Simulated interruption after one durable task")

        monkeypatch.setattr(benchmark, "save_report", checkpoint)
        with pytest.raises(KeyboardInterrupt):
            asyncio.run(benchmark.benchmark("deterministic-v1", ("find_and_read",), path))
        report = json.loads(path.read_text())
        assert report["status"] == "running"
    else:
        report = asyncio.run(benchmark.benchmark("deterministic-v1", ("find_and_read",), path))
        assert report["status"] == "completed"
    assert report == json.loads(path.read_text())
    assert report["passed"] is False
    assert report["complete_acceptance"] is False and report["paid_calls"] == 0
    assert [a["kind"] for a in report["authorizations"]] == ["workspace", "tools"]
    approval = report["authorizations"][1]["approved"]
    assert approval["status"] == "approved" and approval["created_by"] == "operator"
    row = report["tasks"][0]
    assert row["model_calls"] == 1 and row["tool_calls"] == 0
    assert row["checks"]["document_actually_read"] is False
    assert row["run"]["provider_calls"] and not row["run"]["cloud_attempts"]
    assert report["spending_before"]["limit_usd"] == 0
    if not interrupt:
        assert report["spending_after"]["spent_usd"] == 0


def test_execution_probe_uses_post_and_records_unavailable_without_inference(
    benchmark, api_harness, tmp_path
):
    path = tmp_path / "unavailable.json"
    report = asyncio.run(benchmark.benchmark("deterministic-v1", ("python_computation",), path))
    assert ("POST", "/execution/verify", 200) in api_harness, api_harness
    assert report["status"] == "completed" and report["passed"] is False
    assert report["tasks"][0]["unavailable"] == "Test kernel isolation is unavailable."
    assert report["totals"]["model_calls"] == report["totals"]["tool_calls"] == 0


def test_startup_failure_saves_actionable_error_without_inference(benchmark, tmp_path, monkeypatch):
    @contextmanager
    def unavailable(*args):
        raise OSError("Application could not start")
        yield

    monkeypatch.setattr(benchmark, "server", unavailable)
    path = tmp_path / "failed.json"
    report = asyncio.run(benchmark.benchmark("unused", ("find_and_read",), path))
    assert report == json.loads(path.read_text())
    assert report["status"] == "failed" and not report["passed"]
    assert report["tasks"] == [] and report["totals"]["model_calls"] == 0
    assert report["setup_error"]["message"] == "Application could not start"


def row(task, passed, **extra):
    base = {"task": task, "passed": passed, "model_calls": 2, "tool_calls": 1}
    return base | {"input_tokens": 100, "output_tokens": 50, "duration_seconds": 1.5} | extra


def test_summary_counts_pass_rates_costs_and_failure_categories(benchmark):
    runs = [
        {
            "status": "completed",
            "passed": False,
            "paid_calls": 0,
            "tasks": [
                row("read", True),
                row("edit", False, error={"code": "output_limit", "message": "x"}),
            ],
        },
        {
            "status": "completed",
            "passed": False,
            "paid_calls": 0,
            "tasks": [
                row("read", False, checks={"answer": True, "document_actually_read": False}),
                row("edit", True),
            ],
        },
    ]
    summary = benchmark.summarize(runs)
    assert summary["task_attempts"] == 4 and summary["task_passes"] == 2
    assert summary["task_pass_rate"] == 0.5 and summary["all_passed_runs"] == 0
    assert summary["tasks"]["read"]["failures"] == {"check:document_actually_read": 1}
    assert summary["tasks"]["edit"]["failures"] == {"error:output_limit": 1}
    assert summary["tasks"]["edit"]["mean"]["input_tokens"] == 100
    # A refused proposal is an approval failure even with an empty assertion message.
    assert benchmark.failure_category(row("spec", False, approval_error="")) == "approval"
    assert summary["totals"]["duration_seconds"] == 6.0 and summary["paid_calls"] == 0


def test_repeated_runs_use_fresh_state_and_checkpoint_a_summary(benchmark, api_harness, tmp_path):
    path = tmp_path / "repeated.json"
    report = asyncio.run(benchmark.repeated("deterministic-v1", ("find_and_read",), 2, path))
    assert report == json.loads(path.read_text())
    assert len(report["runs"]) == 2 and report["commit"]
    assert report["runs"][0]["application_url"] != report["runs"][1]["application_url"]
    task = report["summary"]["tasks"]["find_and_read"]
    assert task["attempts"] == 2 and task["passes"] == 0
    assert task["failures"] == {"check:document_actually_read+required_tools": 2}
    assert report["summary"]["paid_calls"] == 0


def test_cli_bounds_repeat(benchmark, tmp_path):
    with pytest.raises(SystemExit):
        benchmark.parse_args(
            ["--model", "m", "--report", str(tmp_path / "r.json"), "--repeat", "0"]
        )


def test_cli_rejects_missing_durable_report_before_starting_application(benchmark):
    with pytest.raises(SystemExit) as caught:
        benchmark.parse_args(["--model", "qwen3:4b", "--only", "find_and_read"])
    assert caught.value.code == 2
