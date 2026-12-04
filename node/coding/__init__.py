"""Coding-mode laptop execution: local agents, Git workspaces and guarded results."""

from node.coding.agents import AgentInfo, AgentRun, check_agents, run_agent
from node.coding.workspace import WorkspaceManager

__all__ = ["AgentInfo", "AgentRun", "WorkspaceManager", "check_agents", "run_agent"]
