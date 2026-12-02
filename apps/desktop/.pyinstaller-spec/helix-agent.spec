# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.hooks import collect_all
from PyInstaller.utils.hooks import copy_metadata

datas = [('C:/Users/TG computer/documents/Helix Assitant/apps/desktop/.pyinstaller-work/agent-runtime-data/services/agent', 'services/agent')]
binaries = []
hiddenimports = ['winrt.windows.media.ocr', 'winrt.windows.graphics.imaging', 'winrt.windows.storage.streams', 'winrt.windows.globalization', 'webrtcvad', 'sounddevice', 'soundfile', 'pyaudio', 'scipy', 'scipy.signal', 'numpy', 'keyring.backends.Windows', 'win32process', 'win32gui', 'win32con', 'win32clipboard', 'pythoncom', 'win32com.client', 'pyautogui', 'mouseinfo', 'pygetwindow', 'pymsgbox', 'pyscreeze', 'pytweening', 'pyperclip', 'pyrect']
datas += copy_metadata('edge-tts')
datas += copy_metadata('faster-whisper')
datas += copy_metadata('openwakeword')
datas += copy_metadata('mediapipe')
datas += copy_metadata('onnxruntime')
datas += copy_metadata('playwright')
datas += copy_metadata('tqdm')
hiddenimports += collect_submodules('services.agent')
hiddenimports += collect_submodules('services.agent.computer_runtime')
hiddenimports += collect_submodules('core')
hiddenimports += collect_submodules('ai')
hiddenimports += collect_submodules('browser')
hiddenimports += collect_submodules('memory')
hiddenimports += collect_submodules('mcp')
hiddenimports += collect_submodules('models')
hiddenimports += collect_submodules('perception')
hiddenimports += collect_submodules('plugins')
hiddenimports += collect_submodules('security')
hiddenimports += collect_submodules('skills')
hiddenimports += collect_submodules('tasks')
hiddenimports += collect_submodules('tools')
hiddenimports += collect_submodules('edge_tts')
tmp_ret = collect_all('keyring')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('cryptography')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('sounddevice')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('openwakeword')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('cv2')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('mediapipe')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('faster_whisper')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('onnxruntime')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('playwright')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('winrt')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['C:/Users/TG computer/documents/Helix Assitant/scripts/helix_agent_launcher.py'],
    pathex=['C:/Users/TG computer/documents/Helix Assitant', 'C:/Users/TG computer/documents/Helix Assitant/services/agent'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['services.agent.tests', 'services.agent.script', 'services.agent.get_quiz', 'services.agent.tests.conftest', 'services.agent.tests.test_adaptive_learning', 'services.agent.tests.test_agent_collaboration_tools', 'services.agent.tests.test_agent_core', 'services.agent.tests.test_agent_handoff', 'services.agent.tests.test_agent_manager', 'services.agent.tests.test_agent_profiles', 'services.agent.tests.test_ask_user_question_tool', 'services.agent.tests.test_browser_action_planner', 'services.agent.tests.test_browser_and_computer_use_fixes', 'services.agent.tests.test_browser_control_hardening', 'services.agent.tests.test_browser_observer', 'services.agent.tests.test_browser_page_tool', 'services.agent.tests.test_browser_recovery_controller', 'services.agent.tests.test_capability_loading', 'services.agent.tests.test_capability_registry', 'services.agent.tests.test_capability_router_no_mutation', 'services.agent.tests.test_capability_router_v2', 'services.agent.tests.test_chat_pipeline', 'services.agent.tests.test_complex_workflows', 'services.agent.tests.test_computer_runtime', 'services.agent.tests.test_computer_runtime_launch', 'services.agent.tests.test_computer_runtime_text_verification', 'services.agent.tests.test_computer_tool', 'services.agent.tests.test_computer_use_engine', 'services.agent.tests.test_confirmation_manager', 'services.agent.tests.test_context_compression', 'services.agent.tests.test_context_retrieve_isolation', 'services.agent.tests.test_conversation_browser_research_routing', 'services.agent.tests.test_conversation_screen_context', 'services.agent.tests.test_conversation_tool_readiness', 'services.agent.tests.test_delegate_task_tool', 'services.agent.tests.test_desktop_bridge', 'services.agent.tests.test_desktop_control_tool', 'services.agent.tests.test_desktop_event_routing', 'services.agent.tests.test_desktop_readiness_probe', 'services.agent.tests.test_draft_mcp_activation', 'services.agent.tests.test_draft_mcp_server_tool', 'services.agent.tests.test_elevation_and_permissions', 'services.agent.tests.test_event_bus', 'services.agent.tests.test_extraction', 'services.agent.tests.test_fallback_manager', 'services.agent.tests.test_filesystem_tool', 'services.agent.tests.test_free_provider', 'services.agent.tests.test_gesture_events', 'services.agent.tests.test_hardening_regressions', 'services.agent.tests.test_helix_vault_mcp', 'services.agent.tests.test_indexed_file_search_tool', 'services.agent.tests.test_keyless_providers', 'services.agent.tests.test_key_manager', 'services.agent.tests.test_live_voice_meet_collaboration', 'services.agent.tests.test_live_voice_system', 'services.agent.tests.test_llama_server_manager', 'services.agent.tests.test_mcp', 'services.agent.tests.test_memory', 'services.agent.tests.test_model_router', 'services.agent.tests.test_model_system', 'services.agent.tests.test_mouse_control', 'services.agent.tests.test_os_adapter', 'services.agent.tests.test_permission_manager', 'services.agent.tests.test_permission_modes', 'services.agent.tests.test_persistent_tasks', 'services.agent.tests.test_plugin_manager', 'services.agent.tests.test_profile_loading_fixes', 'services.agent.tests.test_project_memory', 'services.agent.tests.test_project_memory_bridge', 'services.agent.tests.test_provider_registry', 'services.agent.tests.test_react_loop_tool_errors', 'services.agent.tests.test_relay_client_hardening', 'services.agent.tests.test_remote_desktop', 'services.agent.tests.test_report_own_task_status_tool', 'services.agent.tests.test_request_capability_tool', 'services.agent.tests.test_request_recovery', 'services.agent.tests.test_runtime_context', 'services.agent.tests.test_runtime_hardening', 'services.agent.tests.test_screen_observation', 'services.agent.tests.test_screen_vision_sampling', 'services.agent.tests.test_script_runner_and_model_rotation', 'services.agent.tests.test_secret_manager', 'services.agent.tests.test_session_approvals', 'services.agent.tests.test_shared_resource_queue', 'services.agent.tests.test_shell_tool', 'services.agent.tests.test_skills', 'services.agent.tests.test_startup_latency_fixes', 'services.agent.tests.test_storage_paths', 'services.agent.tests.test_system_diagnostics_tool', 'services.agent.tests.test_task_checkpoint_store', 'services.agent.tests.test_task_execution_summary', 'services.agent.tests.test_task_manager', 'services.agent.tests.test_tools', 'services.agent.tests.test_tool_registry', 'services.agent.tests.test_user_memory_and_browser_control', 'services.agent.tests.test_voice_audio', 'services.agent.tests.test_voice_confirmations', 'services.agent.tests.test_voice_confirmation_intents', 'services.agent.tests.test_voice_conversation', 'services.agent.tests.test_voice_gesture_detection_broken', 'services.agent.tests.test_voice_response_filter', 'services.agent.tests.test_voice_session', 'services.agent.tests.test_voice_states', 'services.agent.tests.test_wake_word', 'services.agent.tests.test_websocket_auth', 'services.agent.tests.test_workflow_store'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='helix-agent',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='helix-agent',
)
