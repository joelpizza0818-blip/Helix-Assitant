def configure_subagent_delegation(
    settings,
    key_manager,
    tool_registry,
    delegate_task_tool,
    message_subagent_tool=None,
    promote_subagent_tool=None,
    agent_group_tool=None,
    report_own_task_status_tool=None,
    manage_subagents_tool=None,
    draft_mcp_server_tool=None,
    delegate_sequence_tool=None,
):
    # Child agents reuse the active provider session in the managed runtime.
    enabled = (
        settings.get("subagents_enabled", True) is not False
        if isinstance(settings, dict)
        else True
    )
    if enabled:
        tool_registry.register_tool(delegate_task_tool, source="native")
        if delegate_sequence_tool is not None:
            tool_registry.register_tool(delegate_sequence_tool, source="native")
        if message_subagent_tool is not None:
            tool_registry.register_tool(message_subagent_tool, source="native")
        if promote_subagent_tool is not None:
            tool_registry.register_tool(promote_subagent_tool, source="native")
        for tool in (
            agent_group_tool,
            report_own_task_status_tool,
            manage_subagents_tool,
            draft_mcp_server_tool,
        ):
            if tool is not None:
                tool_registry.register_tool(tool, source="native")
    else:
        tool_registry.unregister_tool(delegate_task_tool.name)
        if delegate_sequence_tool is not None:
            tool_registry.unregister_tool(delegate_sequence_tool.name)
        if message_subagent_tool is not None:
            tool_registry.unregister_tool(message_subagent_tool.name)
        if promote_subagent_tool is not None:
            tool_registry.unregister_tool(promote_subagent_tool.name)
        for tool in (
            agent_group_tool,
            report_own_task_status_tool,
            manage_subagents_tool,
            draft_mcp_server_tool,
        ):
            if tool is not None:
                tool_registry.unregister_tool(tool.name)
    return enabled


def safe_subagent_lifecycle_payload(payload):
    """Expose lifecycle state without prompts, results, errors, or credentials."""
    safe = {
        key: payload.get(key)
        for key in (
            "agent_id", "parent_id", "role", "status",
            "task_id", "resource", "profile_id", "name", "color",
            "promotion", "created_at", "started_at", "completed_at",
            "cancellation_reason", "retryable", "retry_count", "retry_of",
        )
        if key in payload
    }
    if payload.get("result") is not None:
        safe["has_result"] = True
    if payload.get("error") is not None:
        safe["failed"] = True
    return safe
