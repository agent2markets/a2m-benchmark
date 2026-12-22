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
from .agy_agent import AgyAgent, agy_version
from .codex_agent import CodexAgent, codex_version
from .gemini_agent import GeminiAgent, gemini_version
from .kimi_agent import KimiAgent, kimi_version
from .llm_api import AnthropicAgent, OpenAICompatAgent
from .pi_agent import PiAgent, pi_version

__all__ = [
    "AgyAgent",
    "AnthropicAgent",
    "BaseAgent",
    "CodexAgent",
    "EpisodeContext",
    "EpisodeTrace",
    "GeminiAgent",
    "KimiAgent",
    "MAX_TOOL_CALLS_PER_EPISODE",
    "OpenAICompatAgent",
    "PiAgent",
    "agy_version",
    "codex_version",
    "create_agent",
    "gemini_version",
    "kimi_version",
    "list_agents",
    "pi_version",
    "register_agent",
]
