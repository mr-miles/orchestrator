"""Attention items and notifications (WORKFLOW.md §2.2): what needs a decision owner, the
inbox, the notifier's sinks, reminders, restarts, and the operator API and CLI that show them."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import sys
import textwrap

import httpx
import pytest
from engine_harness import Flow, scenario

from legion_orch import cli
from legion_orch.config import ATTENTION_KINDS, NotifyConfig, NotifySink, load_config
from legion_orch.notify import Notifier
from legion_orch.workflow import attention
from legion_orch.workflow.model import ChangeStatus


def _events(f: Flow, kind: str) -> list[dict]:
    return [e for e in f.ce.timeline_events() if e["kind"] == kind]


def _recorder(tmp_path) -> tuple[NotifySink, object]:
    """A command sink appending each notification (one JSON line) to a file."""
    out = tmp_path / "notified.jsonl"
    code = ("import sys, pathlib; p = pathlib.Path(sys.argv[1]); "
            "p.open('a').write(sys.stdin.read().strip() + '\\n')")
    return NotifySink(kind="command", argv=[sys.executable, "-c", code, str(out)]), out


def _sent(out) -> list[dict]:
    return [json.loads(x) for x in out.read_text().splitlines()] if out.exists() else []


async def _flow_with(tmp_path, *sinks: NotifySink, **notify) -> Flow:
    """``Flow.create`` with notification sinks configured once the change stands at intake
    (its intent signed: H-0's notifications are not what these tests look at)."""
    f = Flow(tmp_path)
    await f.git.ensure()
    f.ctl.svc.tmp.mkdir(parents=True, exist_ok=True)
    await f.start_change("Say hello")
    f.cfg.notify.sinks = list(sinks)
    for k, v in notify.items():
        setattr(f.cfg.notify, k, v)
    return f


# ====================================================================== items
@scenario()
async def test_a_signoff_is_raised_once_and_resolved_with_its_wait(f: Flow):
    assert f.ce.attention_items == []
    await f.intake()
    assert f.status("H-1") == "working"
    [item] = f.ce.attention_items
    assert (item.kind, item.ticket, item.blocking) == ("gate", "H-1", True)
    assert item.since == f.ticket("H-1").since and item.since
    f.ce.save()                                   # saving again raises nothing new
    msgs = [e["message"] for e in _events(f, "attention") if "H-0" not in e["message"]]
    assert msgs == [f"raised: {item.title}"]      # (H-0, the intent's, was raised and resolved)
    await f.signoff("H-1")
    resolved = [e["message"] for e in _events(f, "attention")
                if e["message"].startswith("resolved") and "H-0" not in e["message"]]
    assert len(resolved) == 1 and resolved[0].endswith(item.title) and " after " in resolved[0]
    assert not any(i.ticket == "H-1" for i in f.ce.attention_items)


async def blocked(f: Flow) -> None:
    r = f.run("intake")
    await f.report(r, [], status="BLOCKED", blocked_reason="the goal is ambiguous",
                   missing_decision="greet in which language?")


@scenario()
async def test_an_escalation_is_an_item_with_its_reason(f: Flow):
    await blocked(f)
    t = f.ticket("intake")
    assert (t.status, t.waiting) == ("waiting", "blocked")
    [item] = f.ce.attention_items
    assert (item.kind, item.detail, item.since, item.blocking) == ("escalation", "blocked",
                                                                   t.since, True)
    assert item.reason and len(item.reason) <= attention.REASON_MAX
    await f.human("intake", "retry", answer="English")
    assert f.ce.attention_items == []


@scenario()
async def test_a_paused_workflow_is_an_item_until_it_resumes(f: Flow):
    await f.change_action("pause")
    [item] = f.ce.attention_items
    assert (item.kind, item.blocking) == ("paused", True)
    await f.change_action("resume")
    assert f.ce.attention_items == []


@scenario()
async def test_an_ended_change_goes_to_the_inbox(f: Flow):
    await blocked(f)
    await f.change_action("abandon", reason="the goal was a duplicate of another change")
    await f.settle()
    assert f.ce.change.status == ChangeStatus.ABANDONED
    [item] = [i for i in f.ce.attention_items if i.kind == attention.CHANGE_ENDED]
    assert not item.blocking and item.detail == "ABANDONED" and "duplicate" in item.reason
    assert not any(i.blocking for i in f.ce.attention_items)


@scenario()
async def test_a_published_change_and_its_retrospective_go_to_the_inbox(f: Flow):
    await f.to_end()
    assert f.ce.change.status == ChangeStatus.READY
    [ended] = f.ce.attention_items
    assert (ended.kind, ended.detail, ended.ticket, ended.blocking) == \
        ("change_ended", "READY", None, False)
    await f.change_action("retrospective")
    await f.settle()
    run_ = f.run("retrospective")
    doc = await f.write(run_, "report.md", "# Retrospective\n\n## Summary\n\nFine.\n")
    await f.report(run_, [doc], outputs={"report": doc})
    retro = [i for i in f.ce.attention_items if i.kind == attention.RETROSPECTIVE]
    assert [(i.ticket, i.detail, i.blocking) for i in retro] == [
        ("retrospective", "attempt-1", False)]
    await f.change_action("retrospective")           # asked again: the next report is a new item
    await f.settle()
    assert not [i for i in f.ce.attention_items if i.kind == attention.RETROSPECTIVE]


def test_attention_kinds_match_the_config():
    assert ATTENTION_KINDS == attention.KINDS


# ====================================================================== notifications
@pytest.mark.anyio
async def test_a_gate_notifies_its_sinks_once_and_records_the_delivery(tmp_path):
    sink, out = _recorder(tmp_path)
    f = await _flow_with(tmp_path, sink, ui_url="https://legion.example/")
    await f.intake()
    [msg] = _sent(out)
    assert (msg["event"], msg["kind"], msg["ticket"], msg["change"]) == \
        ("raised", "gate", "H-1", f.ce.cid)
    assert msg["url"] == f"https://legion.example/#{f.ce.cid}/overview/H-1"
    assert msg["project"] == "engine-test" and msg["approvers"] == ["miles", "ana"]
    assert [e for e in _events(f, "notified") if "sent" in e["message"]]
    await f.signoff("H-1")
    assert len(_sent(out)) == 1                  # resolved is off by default


@pytest.mark.anyio
async def test_inbox_items_are_sent_only_to_sinks_that_ask_for_them(tmp_path):
    sink, out = _recorder(tmp_path)
    sink.items = ["change_ended"]
    f = await _flow_with(tmp_path, sink)
    await blocked(f)                              # an escalation: not this sink's kind
    assert _sent(out) == []
    await f.change_action("abandon")
    await f.settle()
    [msg] = _sent(out)
    assert msg["kind"] == "change_ended" and msg["blocking"] is False


@pytest.mark.anyio
async def test_a_failing_sink_is_retried_then_recorded_without_disturbing_the_change(tmp_path, monkeypatch):
    monkeypatch.setattr(Notifier, "RETRY_DELAYS_S", (0.0, 0.0))
    attempts = tmp_path / "attempts"
    code = f"import sys; open({str(attempts)!r}, 'a').write('x'); sys.exit(3)"
    bad = NotifySink(kind="command", argv=[sys.executable, "-c", code], name="pager")

    f = await _flow_with(tmp_path, bad)
    await f.intake()
    assert f.status("H-1") == "working"
    assert attempts.read_text() == "xxx"
    [ev] = _events(f, "notified")
    assert "raised via pager: failed: RuntimeError: exit 3" in ev["message"]


@pytest.mark.anyio
async def test_resolved_notifications_when_configured(tmp_path):
    sink, out = _recorder(tmp_path)
    f = await _flow_with(tmp_path, sink, resolved=True)
    await f.intake()
    await f.signoff("H-1")
    assert [m["event"] for m in _sent(out)] == ["raised", "resolved"]


def test_reminders_repeat_blocking_items_only():
    sent: list[tuple[str, str]] = []
    cfg = NotifyConfig(remind_after_s=60, items=list(ATTENTION_KINDS),
                       sinks=[NotifySink(kind="command", argv=["x"])])
    n = Notifier(cfg, "p", ["miles"], spawn=lambda c: c.close(), on_result=lambda *a: None)
    n._send = lambda item, event: sent.append((item.ticket, event))
    gate = attention.AttentionItem(change="c1", goal="g", ticket="H-2", kind="gate", detail="H-2",
                                   title="H-2", since="t", blocking=True)
    inbox = attention.AttentionItem(change="c1", goal="g", ticket=None, kind="change_ended",
                                    detail="READY", title="done", since="t", blocking=False)
    n.raised(gate)
    n.raised(inbox)
    n.remind([gate, inbox], now=1e12)
    n.remind([gate, inbox], now=1e12 + 30)            # not yet due again
    n.remind([gate, inbox], now=1e12 + 61)
    assert sent == [("H-2", "raised"), (None, "raised"), ("H-2", "reminder"), ("H-2", "reminder")]
    n.resolved(gate)
    n.remind([inbox], now=1e12 + 1000)
    assert len(sent) == 4


@pytest.mark.anyio
async def test_a_restart_does_not_raise_or_notify_again(tmp_path):
    sink, out = _recorder(tmp_path)
    f = await _flow_with(tmp_path, sink)
    await f.intake()
    assert len(_sent(out)) == 1
    f.ce.flush_timeline(force=True)
    ctl2, ce2 = await f.restart()
    assert [i.key for i in ce2.attention_items] == [i.key for i in f.ce.attention_items]
    assert ce2.st.tickets["H-1"].since == f.ticket("H-1").since
    async with ctl2.svc.lock:
        ce2.recover()                              # saves
    await asyncio.sleep(0.2)
    assert len(_sent(out)) == 1
    assert len([e for e in ce2.timeline_events() if e["kind"] == "attention"
                and "H-0" not in e["message"]]) == 1
    ctl2.notifier.remind(ctl2.attention_items())   # seeded at start-up: not due yet
    await asyncio.sleep(0.2)
    assert len(_sent(out)) == 1


# ====================================================================== sinks over HTTP
class _Server:
    """A minimal HTTP server recording each request (headers and body)."""

    def __init__(self):
        self.requests: list[dict] = []

    async def __aenter__(self):
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.url = f"http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}"
        return self

    async def __aexit__(self, *exc):
        self.server.close()
        await self.server.wait_closed()

    async def _handle(self, reader, writer):
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        lines = head.split("\r\n")
        headers = {k.lower(): v.strip() for k, _, v in (h.partition(":") for h in lines[1:] if h)}
        body = await reader.readexactly(int(headers.get("content-length", 0)))
        self.requests.append({"line": lines[0], "headers": headers, "body": body})
        writer.write(b"HTTP/1.1 200 OK\r\ncontent-length: 0\r\nconnection: close\r\n\r\n")
        await writer.drain()
        writer.close()


@pytest.mark.anyio
async def test_webhook_and_ntfy_sinks(tmp_path, monkeypatch):
    monkeypatch.setenv("HOOK_SECRET", "s3cret")

    async with _Server() as srv:
        hook = NotifySink(kind="webhook", url=f"{srv.url}/hook", secret_env="HOOK_SECRET")
        ntfy = NotifySink(kind="ntfy", url=f"{srv.url}/legion-topic")
        f = await _flow_with(tmp_path, hook, ntfy, ui_url="https://ui/")
        await f.intake()
        for _ in range(50):
            if len(srv.requests) == 2:
                break
            await asyncio.sleep(0.05)
        by_path = {r["line"].split()[1]: r for r in srv.requests}
        wh = by_path["/hook"]
        want = "sha256=" + hmac.new(b"s3cret", wh["body"], hashlib.sha256).hexdigest()
        assert wh["headers"]["x-legion-signature"] == want
        assert json.loads(wh["body"])["ticket"] == "H-1"
        nt = json.loads(by_path["/"]["body"])
        assert nt["topic"] == "legion-topic" and nt["priority"] == 4
        assert nt["click"] == f"https://ui/#{f.ce.cid}/overview/H-1"
        assert nt["title"].startswith("H-1: ")


# ====================================================================== config
@pytest.mark.parametrize("notify, error", [
    ({"items": ["gate", "nope"]}, r"notify\.items\.1\n.*'gate', 'escalation'"),
    ({"sinks": [{"kind": "email"}]}, r"notify\.sinks\.0\.kind\n.*'webhook', 'ntfy' or 'command'"),
    ({"sinks": [{"kind": "webhook"}]}, "url must be"),
    ({"sinks": [{"kind": "command"}]}, "argv is required"),
    ({"sinks": [{"kind": "ntfy", "url": "https://ntfy.sh/t", "colour": 1}]},
     r"notify\.sinks\.0\.colour\n.*Extra inputs"),
])
def test_notify_config_is_validated(tmp_path, notify, error):
    (tmp_path / "c.yaml").write_text(textwrap.dedent(f"""
        project: p
        workspaces: [{{name: app}}]
        decision_owners: [miles]
        sandbox: {{runner: local}}
        notify: {json.dumps(notify)}
    """))
    with pytest.raises(ValueError, match=error):
        load_config(tmp_path / "c.yaml")


# ====================================================================== API and CLI
@scenario()
async def test_operator_api_lists_attention_and_digest(f: Flow):
    from legion_orch.server.web import build_app
    await f.intake()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=build_app(f.ctl)),
                                 base_url="http://op") as c:
        a = (await c.get("/api/attention")).json()
        assert [i["ticket"] for i in a["needs_you"]] == ["H-1"] and a["inbox"] == []
        assert a["needs_you"][0]["key"]
        [summary] = (await c.get("/api/changes")).json()
        assert summary["needs_you"] == 1
        assert (await c.get("/api/digest")).status_code == 400
        d = (await c.get("/api/digest", params={"since": "2000-01-01T00:00:00.000Z"})).json()
        [ch] = d["changes"]
        assert ch["id"] == f.ce.cid and ch["counts"]["runs started"] == 2  # explore, intake
        assert [i["ticket"] for i in d["needs_you"]] == ["H-1"]
        d = (await c.get("/api/digest", params={"since": "2999-01-01T00:00:00.000Z"})).json()
        assert d["changes"] == [] and len(d["needs_you"]) == 1      # waiting items always shown


def test_cli_attention_prints_items_with_links(tmp_path, monkeypatch, capsys):
    item = {"change": "c1", "ticket": "H-2", "title": "H-2: Approve spec & oracle",
            "since": "2026-11-18T00:33:00.000Z", "reason": "", "blocking": True}
    monkeypatch.setattr(cli.OperatorClient, "attention",
                        lambda self: {"needs_you": [item], "inbox": []})
    (tmp_path / "c.yaml").write_text("project: p\nworkspaces: [{name: app}]\ndecision_owners: [m]\n"
                                     "sandbox: {runner: local}\nnotify: {ui_url: 'https://ui/'}\n")
    assert cli.main(["-c", str(tmp_path / "c.yaml"), "attention"]) == 0
    out = capsys.readouterr().out
    assert "Needs you (1)" in out and "https://ui/#c1/overview/H-2" in out and "Inbox (0)" in out


def test_cli_digest_since_accepts_durations():
    assert cli._since("2026-11-18T00:00:00.000Z") == "2026-11-18T00:00:00.000Z"
    assert cli._since("8h").endswith("Z") and cli._since("8h") < cli._since("1m")


def test_notify_config_from_yaml(tmp_path):
    base = "project: p\nworkspaces: [{name: app}]\ndecision_owners: [m]\nsandbox: {runner: local}\n"
    (tmp_path / "c.yaml").write_text(base + textwrap.dedent("""
        notify:
          items: [gate, escalation, change_ended]
          sinks:
            - kind: ntfy
              url: https://ntfy.sh/t
              items: [retrospective]
    """))
    n = load_config(tmp_path / "c.yaml").notify
    assert n.items == ["gate", "escalation", "change_ended"] and n.sinks[0].items == ["retrospective"]
    (tmp_path / "c.yaml").write_text(base + "notify:\n  on: [gate]\n")
    with pytest.raises(ValueError, match="the key is `items:`"):
        load_config(tmp_path / "c.yaml")
