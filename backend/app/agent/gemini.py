"""Gemini provider with manually controlled function calling."""

import asyncio

from google import genai
from google.genai import types

from app.agent.contracts import (
    AgentDecision,
    AgentProtocolError,
    AgentProviderError,
    AgentProviderTimeout,
    AgentToolCall,
    TokenUsage,
)
from app.agent.fallback import ModelRouter
from app.agent.prompts import SYSTEM_PROMPT
from app.agent.provider import AgentProvider
from app.agent.retry import RetryPolicy
from app.config import settings
from app.tools.contracts import ToolResult
from app.tools.registry import ToolRegistry


class GeminiProvider(AgentProvider):
    """Maintain one Gemini conversation per agent run."""

    def __init__(self, registry: ToolRegistry) -> None:
        if not settings.gemini_api_key:
            raise AgentProviderError("GEMINI_API_KEY is not configured")

        if not settings.gemini_model:
            raise AgentProviderError("GEMINI_MODEL is not configured")

        self._client = genai.Client(api_key=settings.gemini_api_key)
        self._history: list[types.Content] = []
        self._pending_calls: tuple[AgentToolCall, ...] = ()
        self._started = False

        declarations = [
            types.FunctionDeclaration(
                name=definition.name,
                description=definition.description,
                parameters_json_schema=(definition.arguments_model.model_json_schema()),
            )
            for definition in registry.list_tools()
        ]

        self._config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            temperature=settings.gemini_temperature,
            max_output_tokens=settings.gemini_max_output_tokens,
            tools=[types.Tool(function_declarations=declarations)],
            automatic_function_calling=(
                types.AutomaticFunctionCallingConfig(disable=True)
            ),
            tool_config=types.ToolConfig(
                function_calling_config=(types.FunctionCallingConfig(mode="AUTO"))
            ),
        )

        self._model_router = ModelRouter(
            primary_model=settings.gemini_model,
            fallback_model=settings.gemini_fallback_model,
            retry_policy=RetryPolicy(
                max_retries=settings.gemini_max_retries,
                base_delay_seconds=(settings.gemini_retry_base_delay_seconds),
            ),
        )

        @property
        def active_model(self) -> str:
            return self._model_router.active_model

        @property
        def fallback_used(self) -> bool:
            return self._model_router.fallback_used

        async def _request_generation(self, model: str):
            return await asyncio.wait_for(
                self._client.aio.models.generate_content(
                    model=model, contents=self._history, config=self._config
                ),
                timeout=settings.gemini_request_timeout_seconds,
            )

    async def start(self, message: str) -> AgentDecision:
        """Start a fresh model conversation."""
        if self._started:
            raise AgentProtocolError("Provider conversation has already started")

        self._started = True
        self._history.append(
            types.Content(
                role="user",
                parts=[
                    types.Part.from_text(text=message),
                ],
            )
        )

        return await self._generate()

    async def respond(self, results: list[ToolResult]) -> AgentDecision:
        """Send actual tool outcomes back to Gemini."""
        if not self._pending_calls:
            raise AgentProtocolError("No pending tool calls to answer")

        if len(results) != len(self._pending_calls):
            raise AgentProtocolError("Tool response count does not match requests")

        parts = []

        for call, result in zip(self._pending_calls, results, strict=True):
            if result.tool != call.name:
                raise AgentProtocolError("Tool response does not match requested tool")

            function_response = types.FunctionResponse(
                name=call.name, response=result.model_dump(mode="json")
            )

            if call.call_id is not None:
                function_response.id = call.call_id

            parts.append(types.Part(function_response=function_response))

        self._history.append(types.Content(role="user", parts=parts))
        self._pending_calls = ()

        return await self._generate()

    @property
    def active_model(self) -> str:
        return self._model_router.active_model

    @property
    def fallback_used(self) -> bool:
        return self._model_router.fallback_used

    async def _request_generation(self, model: str) -> types.GenerateContentResponse:
        return await asyncio.wait_for(
            self._client.aio.models.generate_content(
                model=model, contents=self._history, config=self._config
            ),
            timeout=settings.gemini_request_timeout_seconds,
        )

    async def _generate(self) -> AgentDecision:
        """Generate one bounded model decision."""
        try:
            response = await self._model_router.generate(self._request_generation)

        except TimeoutError as exc:
            raise AgentProviderTimeout("Gemini request exceeded its deadline") from exc

        except asyncio.CancelledError:
            raise

        except Exception as exc:
            raise AgentProviderError(
                f"Gemini request failed: {type(exc).__name__}"
            ) from exc

        if not response.candidates:
            raise AgentProviderError("Gemini returned no response candidates")

        candidate = response.candidates[0]

        if candidate.content is None:
            raise AgentProviderError("Gemini returned no response content")

        # Preserve original provider content, including any
        # metadata required by subsequent function-call turns.
        self._history.append(candidate.content)
        texts = []
        calls = []

        for part in candidate.content.parts or []:
            if part.text and not part.thought:
                texts.append(part.text)

            if part.function_call is not None:
                function_call = part.function_call

                if not function_call.name:
                    raise AgentProtocolError("Model requested an unnamed tool")

                calls.append(
                    AgentToolCall(
                        name=function_call.name,
                        arguments=dict(function_call.args or {}),
                        call_id=function_call.id,
                    )
                )

        self._pending_calls = tuple(calls)
        metadata = response.usage_metadata

        usage = TokenUsage(
            input_tokens=(metadata.prompt_token_count or 0 if metadata else 0),
            output_tokens=(metadata.candidates_token_count or 0 if metadata else 0),
            thinking_tokens=(metadata.thoughts_token_count or 0 if metadata else 0),
            total_tokens=(metadata.total_token_count or 0 if metadata else 0),
        )

        finish_reason = (
            str(candidate.finish_reason) if candidate.finish_reason else None
        )

        return AgentDecision(
            text="\n".join(texts),
            tool_calls=self._pending_calls,
            usage=usage,
            finish_reason=finish_reason,
        )

    async def close(self) -> None:
        """Close synchronous and asynchronous SDK resources."""
        try:
            await self._client.aio.aclose()
        finally:
            self._client.close()
