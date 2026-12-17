"""Live telephony test: real SIP calls through Asterisk, with the real models.

Nothing is mocked: the running backend calls a second Asterisk (`testphone`)
that answers like a customer's phone, plays recorded questions into the call
and records what it hears. It does not involve the public telephone network,
so it costs nothing and reaches nobody. See docs/TELEPHONY.md for setup.

    python scripts/telephony_live_test.py [scenario ...]

Needs: Windows (its speech synthesizer plays the customer), the backend with
TELEPHONY_PROVIDER=asterisk, and TELEPHONY_API_KEY + ASTERISK_ARI_PASSWORD in
the environment. Run it with the backend's virtual environment.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

import httpx
import websockets

API = os.environ.get("LIVE_TEST_API", "http://127.0.0.1:8000") + "/api/v1"
PHONE = os.environ.get("LIVE_TEST_PHONE", "127.0.0.1:8089")
CONTAINER = os.environ.get("LIVE_TEST_CONTAINER", "ai-sales-calling-agent-testphone-1")
PHONE_AUTH = ("phone", os.environ["ASTERISK_ARI_PASSWORD"])
KEY = {"X-API-Key": os.environ["TELEPHONY_API_KEY"]}

LINES = {
    "question": "Hello. Can you tell me what you can help me with?",
    "interrupt": "Wait, wait, sorry. I have a different question. What is your name?",
    "human": "Can I talk to a real person please?",
    "stop": "Please stop calling me.",
    "followup": "Okay. Are you a human or a computer?",
    "need": "Hi. I need earbuds for running.",
    "budget": "That is too expensive. My budget is fifty dollars.",
    "decline": "No thanks. I am not interested.",
    "colleague": "Hello, this is Sarah from the sales team. I can take it from here.",
}


def synthesize(folder: Path) -> None:
    for name, text in LINES.items():
        path = folder / f"{name}.wav"
        script = (
            "Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(8000, 'Sixteen', 'Mono'); "
            f"$s.SetOutputToWaveFile('{path}', $f); $s.Speak('{text}'); $s.Dispose()"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True, capture_output=True)
        subprocess.run(["docker", "cp", str(path), f"{CONTAINER}:/calls/{name}.wav"], check=True, capture_output=True)
    subprocess.run(["docker", "exec", CONTAINER, "chmod", "-R", "a+rX", "/calls"], check=True, capture_output=True)


class Phone:
    """The customer's (and the colleague's) telephone."""

    def __init__(self) -> None:
        self.http = httpx.AsyncClient(base_url=f"http://{PHONE}/ari", auth=PHONE_AUTH, timeout=10)
        self.answered: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
        self.task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> Phone:
        token = base64.b64encode(":".join(PHONE_AUTH).encode()).decode()
        self.ws = await websockets.connect(
            f"ws://{PHONE}/ari/events?app=phone", additional_headers={"Authorization": f"Basic {token}"}
        )
        self.task = asyncio.create_task(self._listen())
        return self

    async def __aexit__(self, *_: Any) -> None:
        assert self.task is not None
        self.task.cancel()
        await self.ws.close()
        await self.http.aclose()

    async def _listen(self) -> None:
        async for message in self.ws:
            event = json.loads(message)
            if event["type"] == "StasisStart":
                await self.answered.put((event["args"][0], event["channel"]["id"]))

    async def pick_up(self, who: str = "customer", timeout: float = 60) -> str:
        kind, channel = await asyncio.wait_for(self.answered.get(), timeout)
        assert kind == who, f"expected the {who} to answer, got {kind}"
        return channel

    async def say(self, channel: str, line: str) -> None:
        r = await self.http.post(f"/channels/{channel}/play", params={"media": f"sound:/calls/{line}"})
        r.raise_for_status()

    async def hang_up(self, channel: str) -> None:
        await self.http.delete(f"/channels/{channel}")

    async def call_the_agent(self) -> str:
        r = await self.http.post("/channels", params={
            "endpoint": "PJSIP/7000@pbx", "app": "phone", "appArgs": "customer", "callerId": "7901",
        })
        r.raise_for_status()
        return r.json()["id"]  # type: ignore[no-any-return]


class Backend:
    def __init__(self) -> None:
        self.http = httpx.AsyncClient(base_url=API, headers=KEY, timeout=30)

    async def dial(self, number: str) -> httpx.Response:
        return await self.http.post("/calls/outbound", json={
            "phone_number": number, "authorized_by": "live telephony test",
            "consent": {"confirmed": True, "source": "simulated phone owned by this project"},
            "purpose": "A test of the calling system.",
        })

    async def call(self, call_id: str) -> dict[str, Any]:
        return (await self.http.get(f"/calls/{call_id}")).json()  # type: ignore[no-any-return]

    async def until(self, call_id: str, timeout: float = 90, **want: str) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            call = await self.call(call_id)
            if all(call.get(k) == v for k, v in want.items()):
                return call
            if time.monotonic() > deadline or (call["ended_at"] and "status" not in want):
                raise AssertionError(f"wanted {want}, got { {k: call[k] for k in ('status', 'result', 'failure_reason', 'handoff_status')} }")
            await asyncio.sleep(0.25)

    async def events(self, call_id: str) -> list[dict[str, Any]]:
        r = await self.http.get("/realtime/events", params={"session_id": call_id})
        return r.json()["items"]  # type: ignore[no-any-return]

    async def event(self, call_id: str, kind: str, count: int = 1, timeout: float = 120) -> dict[str, Any]:
        """Wait until `kind` was logged `count` times in this call."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            found = [e for e in await self.events(call_id) if e["event_type"] == kind]
            if len(found) >= count:
                return found[count - 1]
            await asyncio.sleep(0.2)
        raise AssertionError(f"no {kind} #{count}; got {[e['event_type'] for e in await self.events(call_id)]}")

    async def listening(self, call_id: str, turns: int) -> None:
        """Wait until the AI has finished speaking for the `turns`-th time."""
        await self.event(call_id, "tts_completed", turns)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            spoken = (await self.event(call_id, "tts_completed", turns))["data"]["audio_s"]
            started = await self.event(call_id, "tts_started", turns)
            age = time.time() - _epoch(started["created_at"])
            if age > spoken + 1.0:
                return
            await asyncio.sleep(0.3)

    async def transcribe(self, path: Path) -> str:
        with path.open("rb") as f:
            r = await self.http.post("/stt/transcribe", files={"file": (path.name, f, "audio/wav")}, timeout=180)
        r.raise_for_status()
        return r.json()["transcription"]["text"]  # type: ignore[no-any-return]


def _epoch(value: str) -> float:
    from datetime import datetime

    return datetime.fromisoformat(value).timestamp()


def heard(prefix: str, channel: str, folder: Path) -> Path:
    target = folder / f"{prefix}-{channel}.wav"
    subprocess.run(["docker", "cp", f"{CONTAINER}:/calls/{prefix}-{channel}.wav", str(target)], check=True, capture_output=True)
    return target


def seconds(path: Path) -> float:
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


def summary(call: dict[str, Any]) -> str:
    return ", ".join(f"{k}={call[k]}" for k in ("status", "result", "duration_s", "handoff_status", "failure_reason") if call[k] is not None)


# --- scenarios ----------------------------------------------------------------------------------


async def outcomes(b: Backend, p: Phone, folder: Path) -> None:
    """Busy, rejected, unknown number, no answer, cancelled while ringing, duplicate."""
    for number, status in (("7902", "busy"), ("7903", "rejected"), ("7906", "failed"), ("7904", "no_answer")):
        call = (await b.dial(number)).json()
        done = await b.until(call["id"], status=status)
        assert done["ended_at"] and done["duration_s"] == 0
        print(f"   {number}: {summary(done)}")
    call = (await b.dial("7904")).json()
    await b.until(call["id"], status="ringing")
    again = await b.dial("7904")
    assert again.status_code == 409, again.text
    print("   second call to the same number while it rings: refused (409)")
    await b.http.post(f"/calls/{call['id']}/hangup")
    print("   hung up while ringing:", summary(await b.until(call["id"], status="canceled")))


async def conversation(b: Backend, p: Phone, folder: Path) -> None:
    """Outbound: greeting, question, interruption, then the customer hangs up."""
    call = (await b.dial("7901")).json()
    channel = await p.pick_up()
    await b.until(call["id"], status="in_progress")
    await b.listening(call["id"], 1)  # the greeting
    await p.say(channel, "question")
    reply = await b.event(call["id"], "tts_started", 2)
    print(f"   answer started {reply['data']['response_ms'] / 1000:.1f} s after the end of the question was detected")
    await asyncio.sleep(1.2)
    await p.say(channel, "interrupt")
    cut = await b.event(call["id"], "ai_interrupted")
    print(f"   AI stopped when interrupted ({cut['data']['sentences_heard']} sentence(s) heard)")
    await b.event(call["id"], "tts_started", 3)
    await b.listening(call["id"], 3)
    await p.hang_up(channel)
    done = await b.until(call["id"], status="completed")
    print("  ", summary(done))
    assert done["result"] == "customer_hung_up" and done["duration_s"] > 5
    for line in done["transcript"]:
        print(f"     {line['role']}: {line['text']}")
    assert len(done["transcript"]) >= 4
    audio = heard("heard", channel, folder)
    text = await b.transcribe(audio)
    print(f"   recorded on the customer's phone ({seconds(audio):.0f} s): {text}")
    assert "AI" in text or "A.I." in text, "the greeting was not heard on the phone"


async def handoff(b: Backend, p: Phone, folder: Path) -> None:
    """The customer asks for a person; the colleague answers and they can hear each other."""
    call = (await b.dial("7901")).json()
    customer = await p.pick_up()
    await b.listening(call["id"], 1)
    await p.say(customer, "human")
    await b.until(call["id"], status="transferring")
    colleague = await p.pick_up("colleague")
    done = await b.until(call["id"], handoff_status="completed")
    assert done["status"] == "transferred"
    await asyncio.sleep(0.5)
    await p.say(colleague, "colleague")
    await asyncio.sleep(5)
    await p.say(customer, "question")
    await asyncio.sleep(4)
    await p.hang_up(colleague)
    done = await b.until(call["id"], status="completed")
    print("  ", summary(done))
    assert done["result"] == "transferred"
    on_customer = await b.transcribe(heard("heard", customer, folder))
    on_colleague = await b.transcribe(heard("colleague", colleague, folder))
    print("   customer heard:", on_customer)
    print("   colleague heard:", on_colleague)
    assert "sarah" in on_customer.lower() or "sales team" in on_customer.lower()
    assert "help" in on_colleague.lower()


async def handoff_fails(b: Backend, p: Phone, folder: Path) -> None:
    """The colleague is busy: reported as failed, and the AI carries on."""
    call = (await b.dial("7901")).json()
    customer = await p.pick_up()
    await b.listening(call["id"], 1)
    r = await b.http.post(f"/calls/{call['id']}/transfer", json={"target": "7902"})
    assert r.status_code == 202, r.text
    back = await b.until(call["id"], status="in_progress", handoff_status="failed")
    print("   after the failed transfer:", summary(back), "-", back["handoff_reason"])
    await b.listening(call["id"], 2)
    await p.say(customer, "followup")
    await b.event(call["id"], "ai_response_received")
    await b.listening(call["id"], 3)
    await b.http.post(f"/calls/{call['id']}/hangup")
    done = await b.until(call["id"], status="completed")
    print("  ", summary(done))
    for line in done["transcript"]:
        print(f"     {line['role']}: {line['text']}")


async def hold(b: Backend, p: Phone, folder: Path) -> None:
    """Hold (music) and resume."""
    call = (await b.dial("7901")).json()
    customer = await p.pick_up()
    await b.listening(call["id"], 1)
    assert (await b.http.post(f"/calls/{call['id']}/hold")).json()["status"] == "on_hold"
    await asyncio.sleep(4)
    assert (await b.http.post(f"/calls/{call['id']}/resume")).json()["status"] == "in_progress"
    await b.listening(call["id"], 2)
    await b.http.post(f"/calls/{call['id']}/hangup")
    print("  ", summary(await b.until(call["id"], status="completed")))
    text = await b.transcribe(heard("heard", customer, folder))
    print("   customer heard:", text)
    assert "holding" in text.lower()


async def inbound(b: Backend, p: Phone, folder: Path) -> None:
    """The customer calls us, asks something and then asks not to be called again."""
    await p.call_the_agent()
    channel = await p.pick_up()
    items = (await b.http.get("/calls", params={"active": True, "direction": "inbound"})).json()["items"]
    call_id = items[0]["id"]
    await b.until(call_id, status="in_progress")
    await b.listening(call_id, 1)
    await p.say(channel, "stop")
    done = await b.until(call_id, status="completed")
    print("  ", summary(done))
    for line in done["transcript"]:
        print(f"     {line['role']}: {line['text']}")
    assert done["direction"] == "inbound" and done["result"] == "opted_out"
    number = done["phone_number"]
    refused = await b.dial(number)
    print(f"   calling {number} afterwards: {refused.status_code} {refused.json()['error']['message']}")
    assert refused.status_code == 403
    assert (await b.http.delete(f"/telephony/do-not-call/{number}")).status_code == 204  # clean up


async def inbound_hangup(b: Backend, p: Phone, folder: Path) -> None:
    """The customer calls us and hangs up after an answer."""
    await p.call_the_agent()
    channel = await p.pick_up()
    items = (await b.http.get("/calls", params={"active": True, "direction": "inbound"})).json()["items"]
    call_id = items[0]["id"]
    await b.listening(call_id, 1)
    await p.say(channel, "followup")
    await b.event(call_id, "ai_response_received")
    await b.listening(call_id, 2)
    await p.hang_up(channel)
    done = await b.until(call_id, status="completed", timeout=5)
    print("  ", summary(done))
    for line in done["transcript"]:
        print(f"     {line['role']}: {line['text']}")
    assert done["result"] == "customer_hung_up"


async def recording(b: Backend, p: Phone, folder: Path) -> None:
    """Recorded only with consent; download and delete. Needs TELEPHONY_RECORDING_ENABLED=true."""
    if not (await b.http.get("/telephony/health")).json()["recording_enabled"]:
        print("   skipped: recording is turned off")
        return
    r = await b.http.post("/calls/outbound", json={
        "phone_number": "7901", "authorized_by": "live telephony test",
        "consent": {"confirmed": True, "source": "simulated phone owned by this project", "recording": True},
    })
    call_id = r.json()["id"]
    customer = await p.pick_up()
    await b.listening(call_id, 1)
    await p.say(customer, "followup")
    await asyncio.sleep(4)
    await p.hang_up(customer)
    done = await b.until(call_id, status="completed")
    assert done["recorded"] and done["recording_available"]
    await asyncio.sleep(1)
    r = await b.http.get(f"/calls/{call_id}/recording")
    r.raise_for_status()
    path = folder / "recording.wav"
    path.write_bytes(r.content)
    text = await b.transcribe(path)
    print(f"   recording ({seconds(path):.0f} s): {text}")
    assert "recorded" in text.lower() and "computer" in text.lower()
    assert (await b.http.get(f"/calls/{call_id}/recording", headers={"X-API-Key": "wrong"})).status_code == 401
    assert (await b.http.delete(f"/calls/{call_id}/recording")).status_code == 204
    assert (await b.http.get(f"/calls/{call_id}/recording")).status_code == 404
    print("   refused without the key; deleted on request")


async def provider_lost(b: Backend, p: Phone, folder: Path) -> None:
    """Asterisk dies in the middle of a call, and comes back."""
    pbx = CONTAINER.replace("testphone", "asterisk")
    call = (await b.dial("7901")).json()
    customer = await p.pick_up()
    await b.listening(call["id"], 1)
    subprocess.run(["docker", "kill", pbx], check=True, capture_output=True)
    done = await b.until(call["id"], status="completed")
    print("  ", summary(done))
    assert done["result"] == "provider_disconnected"
    health = await b.http.get("/telephony/health")
    refused = (await b.dial("7902")).json()
    failed = await b.until(refused["id"], status="failed")
    print(f"   health while it is down: {health.status_code} {health.json()['messages'][0]}; new call: {summary(failed)}")
    assert health.status_code == 503
    subprocess.run(["docker", "start", pbx], check=True, capture_output=True)
    await p.hang_up(customer)
    for _ in range(60):
        if (await b.http.get("/telephony/health")).status_code == 200:
            break
        await asyncio.sleep(1)
    await asyncio.sleep(2)
    again = (await b.dial("7902")).json()
    print("   after it came back:", summary(await b.until(again["id"], status="busy")))


async def sales(b: Backend, p: Phone, folder: Path) -> None:
    """A sales conversation: need, budget objection, refusal; the lead is stored and not called again."""
    call = (await b.dial("7901")).json()
    channel = await p.pick_up()
    await b.until(call["id"], status="in_progress")
    await b.listening(call["id"], 1)
    for turn, line in enumerate(("need", "budget", "decline"), start=2):
        await p.say(channel, line)
        reply = await b.event(call["id"], "tts_started", turn)
        print(f"   {line}: answer started after {reply['data']['response_ms'] / 1000:.1f} s")
        await b.listening(call["id"], turn)
    await p.hang_up(channel)
    done = await b.until(call["id"], status="completed")
    for line in done["transcript"]:
        print(f"     {line['role']}: {line['text']}")
    url = f"/sales/conversations/{done['conversation_id']}"
    deadline = time.monotonic() + 60
    while not (found := (await b.http.get(url)).json()).get("insights") and time.monotonic() < deadline:
        await asyncio.sleep(1)
    lead = (await b.http.get(f"/sales/leads/{found['lead_id']}")).json()
    print("   lead:", lead["status"], lead["score"], [o["type"] for o in found["objections"]], found["profile"]["budget"])
    print("   summary:", (found["insights"] or {}).get("summary"))
    assert lead["status"] == "declined" and found["insights"]
    again = await b.dial("7901")
    print("   calling again:", again.status_code, again.json()["error"]["message"])
    assert again.status_code == 403
    await b.http.delete(f"/sales/leads/{lead['id']}")  # or the other scenarios could not call 7901


SCENARIOS = {
    f.__name__: f
    for f in (outcomes, conversation, handoff, handoff_fails, hold, inbound, inbound_hangup, recording, provider_lost, sales)
}


async def main(names: list[str]) -> int:
    failed = 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        synthesize(folder)
        backend = Backend()
        print("health:", json.dumps((await backend.http.get("/telephony/health")).json()))
        async with Phone() as phone:
            for name in names or SCENARIOS:
                test = SCENARIOS[name]
                print(f"\n== {name}: {test.__doc__}")
                try:
                    await test(backend, phone, folder)
                    print("   PASSED")
                except Exception as exc:  # noqa: BLE001
                    failed += 1
                    print(f"   FAILED: {type(exc).__name__}: {exc}")
                    for call in (await backend.http.get("/calls", params={"active": True})).json()["items"]:
                        await backend.http.post(f"/calls/{call['id']}/hangup")
                    await asyncio.sleep(2)
    print(f"\n{failed} failed" if failed else "\nall passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
