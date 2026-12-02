import logging
import re
from .event_bus import EventBus
from .state_manager import StateManager
from .orchestrator import Orchestrator
from .task_manager import TaskManager, TaskStatus
from typing import Optional, TYPE_CHECKING
import uuid
import asyncio
import base64
from datetime import datetime, timezone

if TYPE_CHECKING:
    from ..voice.confirmations import ConversationConfirmationManager

try:
    from ..skills.skill_registry import SkillRegistry
    from ..skills.intent_matcher import IntentMatcher
    from .agent_manager import AgentManager
except ImportError:
    try:
        from services.agent.skills.skill_registry import SkillRegistry
        from services.agent.skills.intent_matcher import IntentMatcher
        from services.agent.core.agent_manager import AgentManager
    except ModuleNotFoundError:
        from skills.skill_registry import SkillRegistry
        from skills.intent_matcher import IntentMatcher
        from core.agent_manager import AgentManager

logger = logging.getLogger(__name__)

# Short acknowledgements after a question are a continuation of that question,
# not a fresh standalone request.  They are only treated as such when the new
# conversation has no usable history and a recent assistant question exists.
_FOLLOWUP_TEXT = re.compile(
    r"^(?:s[ií]+|ya|dale|procede|contin[uú]a(?:r)?|hazlo|hacelo|vale|ok|"
    r"yes|yep|go ahead|please do|adelante)[.!?\s]*$",
    re.IGNORECASE,
)


class Agent:
    def __init__(self, event_bus: EventBus, state_manager: StateManager, orchestrator: Orchestrator, 
                 task_manager: TaskManager, skill_registry: Optional[SkillRegistry] = None, 
                 intent_matcher: Optional[IntentMatcher] = None, agent_manager: Optional[AgentManager] = None,
                 confirmation_manager: Optional["ConversationConfirmationManager"] = None):
        self.event_bus = event_bus
        self.state_manager = state_manager
        self.orchestrator = orchestrator
        self.task_manager = task_manager
        self.skill_registry = skill_registry
        self.intent_matcher = intent_matcher
        self.agent_manager = agent_manager
        self.confirmation_manager = confirmation_manager

        asyncio.create_task(self.event_bus.subscribe("USER_TEXT", self.handle_user_input))
        asyncio.create_task(self.event_bus.subscribe("VOICE_COMMAND", self.handle_user_input))
        asyncio.create_task(self.event_bus.subscribe("GESTURE_CONFIRM", self.handle_gesture_confirm))
        asyncio.create_task(self.event_bus.subscribe("GESTURE_REJECT", self.handle_gesture_reject))
        asyncio.create_task(self.event_bus.subscribe("GESTURE_SEARCH", self.handle_gesture_search))
        asyncio.create_task(self.event_bus.subscribe("GESTURE_STOP", self.handle_gesture_stop))
        asyncio.create_task(self.event_bus.subscribe("GESTURE_CLOSE", self.handle_gesture_close))
        asyncio.create_task(self.event_bus.subscribe("GESTURE_OPEN", self.handle_gesture_open))
        asyncio.create_task(self.event_bus.subscribe("GESTURE_ACTION", self.handle_gesture_action))
        asyncio.create_task(self.event_bus.subscribe("WAIT_CONFIRMATION", self.handle_confirmation_pending))
        asyncio.create_task(self.event_bus.subscribe("CONFIRMATION_RESOLVED", self.handle_confirmation_resolved))

    async def _restore_followup_context(self, payload: dict, context: dict, text: str) -> None:
        """Reattach history when a user answers a question from another chat.

        Voice replies and Desktop text can land in different conversation ids.
        Without this bridge a short "sí" becomes a task whose only context is
        the word itself, and any delegation starts blind.
        """
        stripped = text.strip()
        if not stripped or not _FOLLOWUP_TEXT.match(stripped):
            return
        supplied_history = payload.get("conversation_history")
        if isinstance(supplied_history, list) and len(supplied_history) > 1:
            return

        memory_manager = getattr(self.orchestrator, "memory_manager", None)
        get_context = getattr(memory_manager, "get_conversation_context", None)
        if not callable(get_context):
            return
        try:
            entries = await get_context(limit=60) or []
        except Exception:
            logger.debug("Could not read conversation memory for a follow-up", exc_info=True)
            return

        def time_value(value: object) -> float:
            if isinstance(value, datetime):
                return value.timestamp()
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value)
            return 0.0

        current_conversation = payload.get("conversation_id")
        grouped: dict[str, list] = {}
        for entry in entries:
            metadata = getattr(entry, "metadata", None)
            conversation_id = (
                metadata.get("conversation_id") if isinstance(metadata, dict) else None
            )
            if not isinstance(conversation_id, str) or not conversation_id:
                continue
            if conversation_id == current_conversation:
                continue
            grouped.setdefault(conversation_id, []).append(entry)

        candidates = []
        for conversation_id, items in grouped.items():
            items.sort(key=lambda item: time_value(getattr(item, "created_at", None)))
            if len(items) < 2:
                continue
            last_content = getattr(items[-1], "content", "")
            if not isinstance(last_content, str) or "?" not in last_content:
                continue
            candidates.append((
                time_value(getattr(items[-1], "created_at", None)),
                conversation_id,
                items,
            ))
        if not candidates:
            return

        candidates.sort(key=lambda item: item[0], reverse=True)
        _, conversation_id, items = candidates[0]
        prior_history: list[dict[str, str]] = []
        first_index = max(0, len(items) - 8)
        for index, entry in enumerate(items[first_index:], start=first_index):
            content = getattr(entry, "content", "")
            if not isinstance(content, str) or not content.strip():
                continue
            # Conversation memories are stored as alternating user/assistant
            # pairs by conversation_execution.
            role = "user" if index % 2 == 0 else "assistant"
            prior_history.append({"role": role, "content": content.strip()})
        if not prior_history:
            return
        context["conversation_history"] = prior_history + [
            {"role": "user", "content": stripped}
        ]
        context["continuation_conversation_id"] = conversation_id

        get_tasks = getattr(self.task_manager, "get_tasks", None)
        if callable(get_tasks):
            try:
                tasks = await get_tasks() or []
            except Exception:
                tasks = []
            matches = [
                task for task in tasks
                if isinstance(getattr(task, "context", None), dict)
                and getattr(task, "context", {}).get("conversation_id") == conversation_id
            ]
            if matches:
                matches.sort(
                    key=lambda task: time_value(getattr(task, "created_at", None)),
                    reverse=True,
                )
                context["continuation_task_id"] = getattr(matches[0], "id", None)
        logger.info(
            "FOLLOWUP_CONTEXT_RESTORED conversation=%s task=%s",
            conversation_id,
            context.get("continuation_task_id"),
        )

    async def handle_user_input(self, event_name: str, payload: dict):
        text = payload.get("text", "")
        attachments = payload.get("attachments") or []
        if not text and not attachments:
            return

        task_id = str(uuid.uuid4())
        is_voice_input = (
            event_name == "VOICE_COMMAND"
            or payload.get("input_source") == "voice"
        )
        logger.info(
            "USER_TEXT received source=%s characters=%d",
            "voice" if is_voice_input else "text",
            len(text),
        )
        input_source = payload.get("input_source")
        context = {
            "input_source": (
                "mobile"
                if input_source == "mobile"
                else "voice" if is_voice_input else "text"
            )
        }
        # El chat de Desktop necesita el flujo en vivo: sin esta bandera el orquestador
        # no registra on_text_delta y el renderer solo recibe el mensaje final completo.
        if context["input_source"] == "text":
            context["stream"] = True
        if is_voice_input and payload.get("voice_greeting") is True:
            context["voice_greeting"] = True
        # Conversational confirmations are centralized.  While an action is
        # pending, an explicit yes/no/change resolves it instead of creating a
        # second task.  A plain "yes" with nothing pending remains normal chat.
        confirmation_manager = getattr(self, "confirmation_manager", None)
        if confirmation_manager is not None and text.strip():
            conversation_id = payload.get("conversation_id")
            outcome = await confirmation_manager.try_resolve_text(
                text,
                conversation_id=(
                    conversation_id
                    if isinstance(conversation_id, str) and conversation_id
                    else None
                ),
                source="voice" if is_voice_input else (
                    "mobile" if input_source == "mobile" else "text"
                ),
            )
            if outcome.handled:
                if outcome.decision == "modify" and outcome.followup_text:
                    text = outcome.followup_text
                    logger.info(
                        "CONVERSATION_CONFIRMATION_MODIFIED request_id=%s",
                        outcome.request_id,
                    )
                else:
                    if outcome.decision == "ambiguous" and outcome.message:
                        await self.event_bus.publish(
                            "AGENT_MESSAGE",
                            {
                                "task_id": payload.get("task_id"),
                                "role": "assistant",
                                "content": outcome.message,
                                "timestamp": datetime.now(timezone.utc).isoformat(),
                                "provider": "local",
                                "model": "confirmation",
                            },
                        )
                    return
        project_memory_store = getattr(
            self.orchestrator, "project_memory_store", None
        )
        if project_memory_store is not None and input_source != "mobile":
            try:
                active_project_id = project_memory_store.get_active_project_id()
                conversation_id = payload.get("conversation_id")
                project_id = (
                    project_memory_store.resolve_conversation_project(
                        conversation_id,
                        active_project_id,
                    )
                    if isinstance(conversation_id, str) and conversation_id
                    else active_project_id
                )
                if project_id:
                    context["project_id"] = project_id
            except Exception:
                logger.exception("Could not resolve the HELIX project for this conversation.")
        if attachments:
            context["attachments"] = attachments
            if not text:
                text = "Please inspect the attached file(s) and describe what they contain."
        if payload.get("conversation_id") is not None:
            context["conversation_id"] = payload["conversation_id"]
            context["conversation_history"] = payload.get("conversation_history", [])
        await self._restore_followup_context(payload, context, text)

        # Live Audio participants are ephemeral private chats. Do not create
        # or persist a group for a call; one target is simply one private
        # conversation, while several targets are queried independently.
        target_ids = payload.get("target_agent_ids")
        if not isinstance(target_ids, list) or not target_ids:
            target_id = payload.get("target_agent_id")
            target_ids = [target_id] if isinstance(target_id, str) else []
        target_ids = list(dict.fromkeys(
            item for item in target_ids[:5]
            if isinstance(item, str) and item.strip() and item != "helix"
        ))
        if target_ids and self.agent_manager is not None:
            async def ask(profile_id: str):
                result = await self.agent_manager.chat_with_agent(
                    profile_id, text, attachments=attachments
                )
                return profile_id, result

            try:
                responses = await asyncio.gather(*(ask(profile_id) for profile_id in target_ids))
            except Exception as error:
                logger.exception("Private Live Audio agent request failed")
                await self.event_bus.publish("ORCHESTRATION_FAILED", {
                    "conversation_id": payload.get("conversation_id"),
                    "error": type(error).__name__,
                })
                return
            for profile_id, result in responses:
                profile = self.agent_manager.profile_store.get(profile_id)
                await self.event_bus.publish("ORCHESTRATION_COMPLETED", {
                    "task_id": str(uuid.uuid4()),
                    "response": result.get("response", ""),
                    "input_source": "voice",
                    "conversation_id": payload.get("conversation_id"),
                    "agent_id": profile_id,
                    "agent_name": getattr(profile, "name", profile_id),
                    "agent_color": getattr(profile, "color", "#02b8cc"),
                    "agent_role": getattr(profile, "role", "agent"),
                })
            return
        if input_source == "mobile":
            context["source_device_id"] = payload.get("source_device_id")
            if payload.get("mobile_shell_command") is True:
                context["mobile_shell_command"] = True
                context["requested_skill_tools"] = ["shell_tool"]

        workflow_store = getattr(self.orchestrator, "workflow_store", None)
        if workflow_store is not None and payload.get("mobile_shell_command") is not True:
            requested_workflows = re.findall(
                r"(?<![\w%])%([A-Za-z0-9][A-Za-z0-9_-]{0,63})(?![\w.-])",
                text,
            )
            if requested_workflows:
                try:
                    workflow = workflow_store.get_workflow(
                        requested_workflows[0].lower()
                    )
                except ValueError:
                    logger.info(
                        "Explicit workflow mention %%%s did not match a saved workflow.",
                        requested_workflows[0],
                    )
                else:
                    context["workflow_definition"] = workflow
                    context["workflow_id"] = workflow["id"]
                    context["workflow_input"] = re.sub(
                        r" {2,}",
                        " ",
                        re.sub(
                            rf"(?<![\w%])%{re.escape(requested_workflows[0])}(?![\w.-])",
                            "",
                            text,
                            count=1,
                            flags=re.IGNORECASE,
                        ),
                    ).strip()

        requested_skill_names = re.findall(r"(?<!\w)@([A-Za-z0-9_.-]+)", text)
        automatic_skill_names = []
        intent_matcher = getattr(self, "intent_matcher", None)
        skill_registry = getattr(self, "skill_registry", None)
        if not requested_skill_names and intent_matcher and skill_registry:
            matches = intent_matcher.match(text)
            if matches:
                best_match = matches[0]
                has_unambiguous_lead = (
                    len(matches) == 1
                    or best_match.confidence > matches[1].confidence
                )
                if best_match.confidence >= 0.3 and has_unambiguous_lead:
                    automatic_skill_names = [best_match.skill.name]
                    logger.info(
                        "Automatically selected skill @%s from triggers: %s",
                        best_match.skill.name,
                        ", ".join(best_match.matched_triggers),
                    )

        skill_names = requested_skill_names or automatic_skill_names
        if skill_names and skill_registry:
            skill_instructions = []
            requested_skills = []
            resolved_skills = []
            for requested_name in dict.fromkeys(skill_names):
                skill = skill_registry.get_skill(requested_name)
                if skill is None:
                    skill = next(
                        (
                            candidate
                            for candidate in skill_registry.get_all_skills()
                            if candidate.name.casefold() == requested_name.casefold()
                        ),
                        None,
                    )
                if skill is None:
                    logger.info(
                        "Explicit skill mention @%s did not match an installed skill.",
                        requested_name,
                    )
                    continue
                requested_skills.append(skill.name)
                resolved_skills.append(skill)
                skill_instructions.append(
                    f"Skill @{skill.name} ({skill.description}):\n{skill.instructions}"
                )
            if requested_skills:
                context["requested_skills"] = requested_skills
                context["requested_skill_instructions"] = "\n\n".join(
                    skill_instructions
                )
                context["requested_skill_tools"] = list(
                    dict.fromkeys(
                        tool_name
                        for skill_name in requested_skills
                        for tool_name in skill_registry.get_skill(
                            skill_name
                        ).tools
                    )
                )
                workflow_skill = next(
                    (
                        item
                        for item in resolved_skills
                        if isinstance(item.config, dict)
                        and isinstance(item.config.get("workflow_id"), str)
                        and item.config["workflow_id"]
                    ),
                    None,
                )
                if workflow_skill is not None and "workflow_definition" not in context:
                    workflow_id = workflow_skill.config["workflow_id"]
                    try:
                        workflow = (
                            workflow_store.get_workflow(workflow_id)
                            if workflow_store is not None
                            else None
                        )
                    except ValueError:
                        workflow = None
                    if workflow is not None:
                        context["workflow_definition"] = workflow
                        context["workflow_id"] = workflow["id"]
                        cleaned_input = text
                        for skill_name in requested_skills:
                            cleaned_input = re.sub(
                                rf"(?<!\w)@{re.escape(skill_name)}(?![\w.-])",
                                "",
                                cleaned_input,
                                count=1,
                                flags=re.IGNORECASE,
                            )
                        context["workflow_input"] = re.sub(
                            r" {2,}", " ", cleaned_input
                        ).strip()

        tool_registry = getattr(self.orchestrator, "tool_registry", None)
        get_tools_by_source = getattr(tool_registry, "get_tools_by_source", None)
        if callable(get_tools_by_source):
            mcp_tools = get_tools_by_source("mcp")
            server_tools = {}
            for tool in mcp_tools:
                server_name = getattr(tool, "server_name", None)
                if isinstance(server_name, str) and server_name:
                    server_tools.setdefault(
                        server_name.casefold(),
                        {"name": server_name, "tools": []},
                    )["tools"].append(tool)
            requested_mcp_names = re.findall(
                r"(?<![\w/:])/([A-Za-z0-9][A-Za-z0-9_-]{0,63})(?![\w.-])",
                text,
            )
            requested_server_keys = list(dict.fromkeys(
                name.casefold()
                for name in requested_mcp_names
                if name.casefold() in server_tools
            ))
            if requested_server_keys:
                requested_mcp_servers = [
                    server_tools[key]["name"] for key in requested_server_keys
                ]
                requested_mcp_tools = [
                    tool
                    for server_key in requested_server_keys
                    for tool in server_tools[server_key]["tools"]
                ]
                context["requested_mcp_servers"] = requested_mcp_servers
                context["requested_skill_tools"] = list(dict.fromkeys([
                    *context.get("requested_skill_tools", []),
                    *(tool.name for tool in requested_mcp_tools),
                ]))
                context["requested_mcp_instructions"] = (
                    "The user explicitly mentioned these connected MCP servers: "
                    + ", ".join(f"/{name}" for name in requested_mcp_servers)
                    + ". Prefer their tools when they are relevant to the request: "
                    + ", ".join(tool.name for tool in requested_mcp_tools)
                    + ". Do not call unrelated tools."
                )
        await self.task_manager.create_task(task_id, text, context=context)
        await self.state_manager.update_state(
            current_task_id=task_id,
            agent_status="busy",
        )
        execution = asyncio.create_task(self._execute_task(task_id, text, context))
        register = getattr(self.task_manager, "register_task_handle", None)
        if register is not None:
            await register(task_id, execution)

    async def _execute_task(self, task_id: str, text: str, context: dict):
        execution = asyncio.current_task()
        try:
            await self.orchestrator.execute_task(task_id, text, context=context)
        finally:
            unregister = getattr(self.task_manager, "unregister_task_handle", None)
            if unregister is not None:
                await unregister(task_id, execution)
            state = await self.state_manager.get_state()
            if state.current_task_id == task_id:
                await self.state_manager.update_state(
                    current_task_id=None,
                    agent_status="listening" if state.voice_active else "idle",
                )

    async def handle_confirmation_pending(self, _event_name: str, payload: dict):
        await self.state_manager.update_state(
            active_confirmation_id=payload.get("id"),
            active_confirmation_device_id=payload.get("source_device_id"),
            current_confirmation_pending=True,
        )

    async def handle_confirmation_resolved(self, _event_name: str, payload: dict):
        state = await self.state_manager.get_state()
        if state.active_confirmation_id == payload.get("request_id"):
            await self.state_manager.update_state(
                active_confirmation_id=None,
                active_confirmation_device_id=None,
                current_confirmation_pending=False,
            )

    def _gesture_confirmation_payload(self, state) -> dict:
        """Keep the originating device so device-bound approvals are accepted."""

        payload = {"request_id": state.active_confirmation_id}
        device_id = getattr(state, "active_confirmation_device_id", None)
        if isinstance(device_id, str) and device_id:
            payload["source_device_id"] = device_id
        return payload

    async def handle_gesture_confirm(self, event_name: str, payload: dict):
        state = await self.state_manager.get_state()
        if state.current_confirmation_pending and state.active_confirmation_id:
            await self.event_bus.publish(
                "CONFIRMATION_GRANTED",
                self._gesture_confirmation_payload(state),
            )

    async def handle_gesture_reject(self, event_name: str, payload: dict):
        state = await self.state_manager.get_state()
        if state.current_confirmation_pending and state.active_confirmation_id:
            await self.event_bus.publish(
                "CONFIRMATION_REJECTED",
                self._gesture_confirmation_payload(state),
            )

    async def handle_gesture_search(self, event_name: str, payload: dict):
        logger.info("Triggering web research via gesture")
        task_id = str(uuid.uuid4())
        await self.task_manager.create_task(task_id, "Perform web research")
        asyncio.create_task(self.orchestrator.execute_task(task_id, "Perform web research on current screen context", context={"role": "research"}))

    async def handle_gesture_stop(self, event_name: str, payload: dict):
        state = await self.state_manager.get_state()
        if state.current_task_id:
            await self.task_manager.cancel(state.current_task_id)

    async def handle_gesture_close(self, event_name: str, payload: dict):
        logger.info("Closing HELIX floating window or Toolbox via gesture")
        await self.event_bus.publish(
            "WINDOW_ACTION",
            {"action": "HIDE_FLOATING_OR_TOOLBOX"},
        )

    async def handle_gesture_open(self, event_name: str, payload: dict):
        logger.info("Opening HELIX floating window or Toolbox via gesture")
        await self.event_bus.publish(
            "WINDOW_ACTION",
            {"action": "SHOW_FLOATING_OR_TOOLBOX"},
        )

    async def handle_gesture_action(self, _event_name: str, payload: dict):
        action = str(payload.get("action", "")).upper()
        gesture_handlers = {
            "CONFIRM": self.handle_gesture_confirm,
            "REJECT": self.handle_gesture_reject,
            "SEARCH": self.handle_gesture_search,
            "STOP": self.handle_gesture_stop,
            "CLOSE": self.handle_gesture_close,
            "OPEN": self.handle_gesture_open,
        }
        handler = gesture_handlers.get(action)
        if handler:
            await handler(_event_name, payload)
            return
        if action == "SCREENSHOT_ANALYZE":
            await self.event_bus.publish(
                "USER_TEXT",
                {"text": "Analyze the current screen and summarize what is visible.", "input_source": "gesture"},
            )
            return
        if action == "TOGGLE_VOICE":
            await self.event_bus.publish("VOICE_TOGGLE", {"source": "gesture"})
            return
        if action != "CUSTOM_COMMAND":
            logger.warning("Ignoring unsupported learned hand action %r", action)
            return
        command = payload.get("custom_command")
        if not isinstance(command, str) or not command.strip():
            logger.warning("Ignoring learned custom hand action without a command.")
            return
        shell = self.orchestrator.tool_registry.get_tool("shell_tool")
        if shell is None:
            logger.error("Custom gesture command ignored: shell tool is unavailable")
            return
        task_id = str(uuid.uuid4())
        await self.task_manager.create_task(task_id, "Run custom hand command", context={"input_source": "gesture"})
        try:
            outcome = await self.orchestrator.react_loop.execute_planned_tool(
                "shell_tool",
                {"command": command},
                task_id=task_id,
                task_description="Run the user-configured custom gesture command.",
            )
            if outcome.success:
                await self.task_manager.set_result(task_id, result=outcome.output)
                await self.task_manager.update_status(task_id, TaskStatus.COMPLETED)
            else:
                await self.task_manager.set_result(
                    task_id,
                    result=None,
                    error=outcome.output,
                )
                await self.task_manager.update_status(task_id, TaskStatus.FAILED)
        except Exception as error:
            logger.exception("Custom gesture command failed")
            await self.task_manager.set_result(task_id, result=None, error=type(error).__name__)
            await self.task_manager.update_status(task_id, TaskStatus.FAILED)
        finally:
            release_resources = getattr(
                self.orchestrator.react_loop, "release_task_resources", None
            )
            if callable(release_resources):
                await release_resources(task_id)
