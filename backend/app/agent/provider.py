"""Abstract interface for conversational agent providers."""

from abc import ABC, abstractmethod

from app.agent.contracts import AgentDecision
from app.tools.contracts import ToolResult


class AgentProvider(ABC):
    """Model provider with explicit tool execution boundaries."""

    @abstractmethod
    async def start(self, message: str) -> AgentDecision:
        """Start a new investigation conversation."""

    @abstractmethod
    async def respond(self, results: list[ToolResult]) -> AgentDecision:
        """Return actual tool results to the model."""

    @abstractmethod
    async def close(self) -> None:
        """Release provider resources."""
