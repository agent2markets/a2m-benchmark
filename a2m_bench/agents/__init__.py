"""Agent and model adapter plugins."""
from .base import (
    BaseAgent,
    EpisodeContext,
    EpisodeTrace,
    MAX_TOOL_CALLS_PER_EPISODE,
    create_agent,
    list_agents,
    register_agent,
)
from .llm_api import AnthropicAgent, OpenAICompatAgent
from .pi_agent import PiAgent, pi_version

__all__ = [
    "AnthropicAgent",
    "BaseAgent",
    "EpisodeContext",
    "EpisodeTrace",
    "MAX_TOOL_CALLS_PER_EPISODE",
    "OpenAICompatAgent",
    "PiAgent",
    "create_agent",
    "list_agents",
    "pi_version",
    "register_agent",
]
