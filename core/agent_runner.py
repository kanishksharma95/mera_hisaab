"""
In-process bridge between the Django web app and the Mera Hisaab ADK agent.

The agent package (``mh_agent``) lives in the sibling ``mera_hisaab_agent/``
folder with its own venv for *standalone* runs. When embedded here, we import it
into the running web process and drive it with a single long-lived ADK Runner.

Key guarantees:
- **Multi-tenant**: every call is wrapped in ``tenant_scope(business_id, user_id)``
  so all 19 tools resolve to the *logged-in shopkeeper's* business and act as
  that real user — never a hardcoded tenant.
- **Multi-turn**: one in-memory ADK session per (business, user) keeps short
  conversation history alive for the lifetime of the web worker process.
- **Lazy**: the agent + Gemini client are built on first use, so importing this
  module (and running the rest of the app) stays cheap and never fails if the
  agent is misconfigured — the error surfaces only when the assistant is used.
"""
from __future__ import annotations

import asyncio
import os
import queue
import sys
import threading
from concurrent.futures import TimeoutError as FuturesTimeout
from queue import Empty
from pathlib import Path

from core.assistant_cards import build_card, build_suggestions

# ADK tools call the Django ORM synchronously from inside async tool functions;
# allow that (we run one blocking agent turn per request, which is acceptable).
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")

# Make the sibling agent package importable: mh_agent lives inside
# <project_root>/mera_hisaab_agent/.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_AGENT_ROOT = _PROJECT_ROOT / "mera_hisaab_agent"
if _AGENT_ROOT.is_dir() and str(_AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(_AGENT_ROOT))

_APP_NAME = "mera_hisaab_agent"

# Tool outcomes worth keeping an audit row for (a request still awaiting the
# shopkeeper's consent has not changed anything yet).
_AUDITED_STATUSES = ("success", "error", "forbidden")

# How long one turn may take before the caller gives up on it.
_TURN_TIMEOUT = 120

# Substrings that mark a transient upstream problem (Gemini overload/5xx,
# network) rather than a bug — those should read as "try again".
_TRANSIENT_MARKERS = (
    "503", "unavailable", "overloaded", "429",
    "resource_exhausted", "deadline", "timeout",
)


def _as_agent_error(exc: Exception) -> Exception:
    """Classify an exception loosely by status/name, without coupling this
    module to the genai error classes."""
    text = f"{type(exc).__name__}: {exc}".lower()
    if any(marker in text for marker in _TRANSIENT_MARKERS):
        return AgentUnavailable(str(exc))
    return exc

# Lazily-built singletons, guarded by a lock (gunicorn workers are single-process
# but may serve concurrent async work).
_lock = threading.Lock()
_runner = None
_session_service = None


class AgentUnavailable(RuntimeError):
    """Raised when the agent cannot be initialised (missing key, import error)."""


def _build_runner():
    """Build the ADK Runner + session service once per process."""
    global _runner, _session_service

    # Single chokepoint for reaching the real model, so one flag can stop the
    # test suite (or a locked-down environment) from ever calling out.
    from django.conf import settings

    if not getattr(settings, "ASSISTANT_ALLOW_LIVE_CALLS", True):
        raise AgentUnavailable(
            "Live AI Sahayak calls are disabled (ASSISTANT_ALLOW_LIVE_CALLS is off). "
            "In tests, mock core.agent_runner.run_turn or stream_turn — and read a "
            "streaming response INSIDE the mock.patch block, since it is lazy."
        )

    if _runner is not None:
        return _runner

    with _lock:
        if _runner is not None:
            return _runner
        try:
            from google.adk.runners import Runner
            from google.adk.sessions import InMemorySessionService
            from mh_agent.agent import root_agent
        except Exception as exc:  # pragma: no cover - env/config failure
            raise AgentUnavailable(
                f"Mera Hisaab AI agent could not be loaded: {exc}"
            ) from exc

        _session_service = InMemorySessionService()
        _runner = Runner(
            app_name=_APP_NAME,
            agent=root_agent,
            session_service=_session_service,
            auto_create_session=True,
        )
    return _runner


# A single long-lived event loop on a daemon thread. Running the async ADK agent
# here (instead of a fresh loop per call) keeps the Gemini async HTTP client alive
# and reusable across turns, and avoids "Event loop is closed" teardown noise.
_loop = None
_loop_lock = threading.Lock()


def _get_loop():
    global _loop
    if _loop is not None:
        return _loop
    with _loop_lock:
        if _loop is not None:
            return _loop
        loop = asyncio.new_event_loop()
        t = threading.Thread(
            target=loop.run_forever, name="mh-agent-loop", daemon=True
        )
        t.start()
        _loop = loop
    return _loop


def _session_id(business_id: int, user_id: int) -> str:
    """One persistent conversation per (business, user) within this process."""
    return f"b{int(business_id)}-u{int(user_id)}"


def _trim(value, _depth: int = 0):
    """Shrink a tool payload to something safe to store in an audit row.

    Keeps the shape recognisable while bounding how much text and how many
    rows a single conversation turn can write into the database.
    """
    if _depth > 3:
        return "…"
    if isinstance(value, str):
        return value if len(value) <= 500 else value[:500] + "…"
    if isinstance(value, dict):
        return {str(k): _trim(v, _depth + 1) for k, v in list(value.items())[:25]}
    if isinstance(value, (list, tuple)):
        trimmed = [_trim(v, _depth + 1) for v in list(value)[:20]]
        if len(value) > 20:
            trimmed.append(f"…and {len(value) - 20} more")
        return trimmed
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _trim(str(value), _depth)


def _normalise_pending(tool_name: str, payload: dict) -> dict:
    """Turn a tool's `pending_confirmation` response into a UI-renderable card.

    Both the tool itself and the defence-in-depth guardrail can request
    confirmation, and they word it slightly differently, so normalise here.
    The confirm/cancel replies are generated from the proposed action rather
    than assumed, so the browser never has to know anything about the action.
    """
    action = str(payload.get("action") or tool_name or "").strip()
    details = payload.get("details")
    if not isinstance(details, dict):
        planned = payload.get("planned_parameters")
        details = planned if isinstance(planned, dict) else {}
    # `confirm` is the gate flag, not a detail worth showing the shopkeeper.
    details = {k: v for k, v in details.items() if k != "confirm"}

    return {
        "action": action,
        "tool": tool_name,
        "message": str(payload.get("message") or "").strip(),
        "details": details,
        "confirm_reply": (
            f"Confirmed. Go ahead and execute '{action}' now with exactly the "
            f"parameters you just proposed (confirm=True). Do not change any value."
        ),
        "cancel_reply": (
            f"Cancelled. Do not execute '{action}'. Nothing should be saved."
        ),
    }


async def _replay_history(session_id: str, adk_user_id: str, history, author: str) -> None:
    """Rebuild a fresh ADK session from turns persisted by the web app.

    Called only when the in-memory session is missing (first turn, worker
    restart, or a different worker), so an ongoing conversation keeps its
    context instead of starting over.
    """
    if not history:
        return

    from google.adk.events.event import Event
    from google.genai import types

    session = await _session_service.get_session(
        app_name=_APP_NAME, user_id=adk_user_id, session_id=session_id
    )
    if session is None:
        return

    for role, text in history:
        text = (text or "").strip()
        if not text:
            continue
        is_user = role == "user"
        await _session_service.append_event(
            session,
            Event(
                author="user" if is_user else author,
                content=types.Content(
                    role="user" if is_user else "model",
                    parts=[types.Part(text=text)],
                ),
            ),
        )


def _step_label(tool_name: str) -> str:
    """A readable progress label derived from the tool's own name."""
    name = (tool_name or "").strip()
    if name.endswith("_tool"):
        name = name[: -len("_tool")]
    return name.replace("_", " ").strip()


async def _aturn(
    business_id: int,
    user_id: int,
    message: str,
    session_id: str,
    history=None,
    stream: bool = False,
    image=None,
):
    """Run one agent turn, yielding progress events and finally a 'done' event.

    Both the plain JSON endpoint and the streaming one go through here, so the
    two can never drift apart. Progress events are only produced when
    ``stream`` is set; the final event is always the same shape.
    """
    from google.genai import types

    from mh_agent.callbacks import WRITE_TOOLS
    from mh_agent.context import tenant_scope

    runner = _build_runner()
    adk_user_id = f"u{int(user_id)}"

    # A photo (supplier bill, handwritten khata page) rides along as a second
    # part of the same user turn, so the model sees picture and question
    # together. `image` is (mime_type, bytes), already validated and shrunk.
    parts = [types.Part(text=message)]
    if image:
        mime_type, data = image
        parts.append(
            types.Part(inline_data=types.Blob(mime_type=mime_type, data=data))
        )
    content = types.Content(role="user", parts=parts)

    # Scope the WHOLE run (incl. every awaited tool call) to this tenant + actor.
    with tenant_scope(business_id, user_id):
        # Ensure the session exists so history accrues across turns.
        existing = await _session_service.get_session(
            app_name=_APP_NAME, user_id=adk_user_id, session_id=session_id
        )
        if existing is None:
            await _session_service.create_session(
                app_name=_APP_NAME, user_id=adk_user_id, session_id=session_id
            )
            # This worker has never seen the conversation — restore it from the DB.
            await _replay_history(
                session_id, adk_user_id, history, getattr(runner.agent, "name", "model")
            )

        final_text_parts: list[str] = []
        pending: dict | None = None
        # Glanceable cards built from successful reads, plus the tools that
        # ran, which decide the follow-up suggestions.
        cards: list[dict] = []
        used_tools: list[str] = []
        # function_call id -> proposed arguments, so a tool result can be
        # audited together with what the model actually asked for.
        proposed: dict[str, dict] = {}
        actions: list[dict] = []

        run_config = _stream_config() if stream else None

        async for event in runner.run_async(
            user_id=adk_user_id,
            session_id=session_id,
            new_message=content,
            run_config=run_config,
        ):
            if not (event.content and event.content.parts):
                continue

            # Incremental text from the model, when streaming is on.
            if stream and getattr(event, "partial", False):
                for part in event.content.parts:
                    if getattr(part, "text", None):
                        yield {"type": "delta", "text": part.text}
                continue

            for part in event.content.parts:
                call = getattr(part, "function_call", None)
                if call is not None:
                    proposed[call.id or call.name] = dict(call.args or {})
                    if stream:
                        yield {"type": "step", "label": _step_label(call.name)}

                # Watch tool results so a write awaiting consent can be rendered
                # as an explicit Confirm / Cancel card instead of relying on the
                # shopkeeper typing "haan".
                response = getattr(part, "function_response", None)
                if response is not None:
                    payload = response.response
                    if isinstance(payload, dict):
                        status = str(payload.get("status") or "").lower()

                        if status == "success":
                            used_tools.append(response.name)
                            card = build_card(response.name, payload)
                            # One card per kind of lookup: a model that calls
                            # the same tool twice should not stack duplicates.
                            if card is not None and card not in cards:
                                cards.append(card)

                        if status == "pending_confirmation":
                            pending = _normalise_pending(response.name, payload)
                        elif status == "success" and response.name in WRITE_TOOLS:
                            # The write actually went through — drop a stale card.
                            pending = None

                        # Audit every attempted write, including refusals, so a
                        # surprising change can be traced back to this turn.
                        if response.name in WRITE_TOOLS and status in _AUDITED_STATUSES:
                            actions.append({
                                "tool": response.name,
                                "status": status,
                                "arguments": _trim(
                                    proposed.get(response.id or response.name, {})
                                ),
                                "result": _trim(payload),
                            })

                if event.is_final_response() and getattr(part, "text", None):
                    final_text_parts.append(part.text)

    reply = "".join(final_text_parts).strip()
    yield {
        "type": "done",
        "reply": reply or "Maaf kijiye, main abhi jawab nahi de paaya. Dobara poochhein.",
        "pending": pending,
        "actions": actions,
        "cards": cards,
        # A write awaiting consent owns the moment; offering unrelated next
        # steps beside it would compete with the Confirm button.
        "suggestions": [] if pending else build_suggestions(used_tools),
    }


def _stream_config():
    """RunConfig that asks Gemini for incremental (SSE) responses."""
    from google.adk.agents.run_config import RunConfig, StreamingMode

    return RunConfig(streaming_mode=StreamingMode.SSE)


async def _arun(
    business_id: int,
    user_id: int,
    message: str,
    session_id: str,
    history=None,
    image=None,
) -> dict:
    """Collect a whole turn into a single result dict."""
    final = None
    async for event in _aturn(
        business_id, user_id, message, session_id, history, image=image
    ):
        if event.get("type") == "done":
            final = event
    return final or {
        "reply": "Maaf kijiye, main abhi jawab nahi de paaya. Dobara poochhein.",
        "pending": None,
        "actions": [],
        "cards": [],
        "suggestions": [],
    }


def reset_session(business_id: int, user_id: int) -> None:
    """Forget this user's in-memory conversation (used by "clear chat").

    Safe to call before the agent has ever been built: there is then nothing
    to forget.
    """
    if _runner is None or _session_service is None:
        return

    session_id = _session_id(business_id, user_id)
    adk_user_id = f"u{int(user_id)}"

    async def _drop():
        try:
            await _session_service.delete_session(
                app_name=_APP_NAME, user_id=adk_user_id, session_id=session_id
            )
        except Exception:  # pragma: no cover - already gone is fine
            pass

    try:
        asyncio.run_coroutine_threadsafe(_drop(), _get_loop()).result(timeout=10)
    except Exception:  # pragma: no cover - never block clearing the UI
        pass


def run_turn(
    business_id: int, user_id: int, message: str, history=None, image=None
) -> dict:
    """Synchronous entry point for Django views.

    Runs one agent turn for the given tenant/actor and returns
    ``{"reply": str, "pending": dict | None}``. ``history`` is an ordered list
    of ``(role, text)`` tuples used only when this worker has no live session
    for the user. Raises ``AgentUnavailable`` if the agent cannot run at all.
    """
    message = (message or "").strip()
    if not message:
        return {
            "reply": "Kuch to poochhiye — main aapki dukaan ke hisaab-kitaab mein madad kar sakta hoon.",
            "pending": None,
            "actions": [],
        }

    session_id = _session_id(business_id, user_id)
    loop = _get_loop()
    future = asyncio.run_coroutine_threadsafe(
        _arun(business_id, user_id, message, session_id, history, image), loop
    )
    try:
        # Bound how long a single turn may block a web worker.
        return future.result(timeout=_TURN_TIMEOUT)
    except FuturesTimeout as exc:
        future.cancel()
        raise AgentUnavailable("AI Sahayak ne jawab dene mein bahut der laga di.") from exc
    except Exception as exc:
        raise _as_agent_error(exc) from exc


def stream_turn(
    business_id: int, user_id: int, message: str, history=None, image=None
):
    """Yield progress events for one turn: 'step', 'delta', then 'done'.

    This is a *synchronous* generator so a Django view can stream it straight
    out. The agent itself still runs on the shared background loop; events are
    handed over through a thread-safe queue.
    """
    message = (message or "").strip()
    if not message:
        yield {
            "type": "done",
            "reply": "Kuch to poochhiye — main aapki dukaan ke hisaab-kitaab mein madad kar sakta hoon.",
            "pending": None,
            "actions": [],
        }
        return

    session_id = _session_id(business_id, user_id)
    bridge: "queue.Queue" = queue.Queue()
    finished = object()

    async def _producer():
        try:
            async for event in _aturn(
                business_id, user_id, message, session_id, history,
                stream=True, image=image,
            ):
                bridge.put(event)
        except Exception as exc:  # surfaced to the caller below
            bridge.put(exc)
        finally:
            bridge.put(finished)

    future = asyncio.run_coroutine_threadsafe(_producer(), _get_loop())

    try:
        while True:
            try:
                item = bridge.get(timeout=_TURN_TIMEOUT)
            except Empty as exc:
                future.cancel()
                raise AgentUnavailable(
                    "AI Sahayak ne jawab dene mein bahut der laga di."
                ) from exc

            if item is finished:
                return
            if isinstance(item, Exception):
                raise _as_agent_error(item)
            yield item
    finally:
        # A browser that goes away mid-answer must not leave the turn running
        # against the model any longer than the caller is willing to wait.
        if not future.done():
            future.cancel()


def ask_agent(business_id: int, user_id: int, message: str) -> str:
    """Backwards-compatible wrapper: run one turn and return just the reply text."""
    return run_turn(business_id, user_id, message)["reply"]
