import json
import logging
import os

from google.adk.agents.run_config import RunConfig
from google.adk.models import Gemini
from google.adk.runners import InMemoryRunner
from google.genai import types

DEFAULT_MODEL = "gemini-3.5-flash-lite"


def make_model(override_var: str) -> Gemini:
    """Per-agent env var, then SDLC_MODEL, then the default. Retries rate
    limits and server errors per request, so tool loops survive them."""
    name = os.environ.get(override_var) or os.environ.get("SDLC_MODEL") or DEFAULT_MODEL
    return Gemini(
        model=name,
        retry_options=types.HttpRetryOptions(
            attempts=8, initial_delay=4, max_delay=60,
            http_status_codes=[429, 500, 503],
        ),
    )


class Conversation:
    """One agent with a persistent session, so follow-ups keep context."""

    def __init__(self, agent, max_llm_calls: int = 10, log=None):
        self._log = log or logging.getLogger("sdlc")
        self.tokens = [0, 0]  # prompt, output
        self._runner = InMemoryRunner(agent=agent, app_name=agent.name)
        self._app = agent.name
        self._config = RunConfig(max_llm_calls=max_llm_calls)
        self._session_id = None

    async def send(self, message: str) -> str:
        if self._session_id is None:
            session = await self._runner.session_service.create_session(
                app_name=self._app, user_id="pipeline"
            )
            self._session_id = session.id
        self._log.debug("%s prompt:\n%s", self._app, message[:20000])
        text = ""
        async for event in self._runner.run_async(
            user_id="pipeline", session_id=self._session_id, run_config=self._config,
            new_message=types.Content(role="user", parts=[types.Part(text=message)]),
        ):
            usage = event.usage_metadata
            if usage:
                self.tokens[0] += usage.prompt_token_count or 0
                self.tokens[1] += usage.candidates_token_count or 0
            for call in event.get_function_calls():
                args = ", ".join(f"{v!r:.60}" for v in (call.args or {}).values())
                self._log.info("%s: %s(%.150s)", self._app, call.name, args)
                self._log.debug("%s call %s %.3000s", self._app, call.name,
                                json.dumps(dict(call.args or {}), default=str))
            for reply in event.get_function_responses():
                self._log.debug("%s result of %s: %.3000s", self._app, reply.name,
                                json.dumps(reply.response, default=str))
            if event.is_final_response() and event.content and event.content.parts:
                text = "".join(p.text or "" for p in event.content.parts)
        self._log.debug("%s reply:\n%.20000s", self._app, text)
        return text
