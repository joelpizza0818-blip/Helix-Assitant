import { contextBridge, ipcRenderer } from 'electron'

// Type-safe event listener cleanup
function createEventListener<T>(channel: string, fn: (data: T) => void): () => void {
  const listener = (_event: Electron.IpcRendererEvent, data: T) => fn(data)
  ipcRenderer.on(channel, listener)
  return () => ipcRenderer.removeListener(channel, listener)
}

// Expose HELIX API to renderer via contextBridge
// NEVER expose raw ipcRenderer — only specific allowed methods
contextBridge.exposeInMainWorld('helix', {
  // Send text command to agent
  sendMessage: (payload: {
    text: string
    conversation_id: string
    conversation_history: Array<{ role: 'user' | 'assistant'; content: string }>
    attachments?: Array<{ name: string; mime_type: string; size: number; data_base64: string }>
  }): Promise<void> => ipcRenderer.invoke('helix:send-message', payload),

  requestAgent: (type: string, payload?: unknown): Promise<unknown> =>
    ipcRenderer.invoke('helix:agent-request', { type, payload: payload ?? {} }),

  // Cancel a running background task
  cancelTask: (taskId: string): void => {
    ipcRenderer.send('helix:cancel-task', taskId)
  },

  pauseTask: (taskId: string): void => {
    ipcRenderer.send('helix:pause-task', taskId)
  },

  resumeTask: (taskId: string): void => {
    ipcRenderer.send('helix:resume-task', taskId)
  },

  emergencyStop: (): void => {
    ipcRenderer.send('helix:emergency-stop')
  },

  dismissConfirmationToast: (requestId: string): void => {
    ipcRenderer.send('helix:dismiss-confirmation-toast', requestId)
  },

  // Confirm a pending action
  confirmAction: (requestId: string): void => {
    ipcRenderer.send('helix:confirm-action', requestId)
  },

  // Reject a pending action
  rejectAction: (requestId: string): void => {
    ipcRenderer.send('helix:reject-action', requestId)
  },

  // Answer the main agent's multiple-choice question card
  answerUserQuestion: (requestId: string, key: string, text?: string): void => {
    ipcRenderer.send('helix:answer-question', { requestId, key, text: text ?? '' })
  },

  quit: (): void => {
    ipcRenderer.send('helix:quit')
  },

  // Open the Toolbox window
  openToolbox: (): void => {
    ipcRenderer.send('helix:open-toolbox')
  },

  openAgentPanel: (): void => {
    ipcRenderer.send('helix:open-agent-panel')
  },

  toggleOrchestrationGraph: (): void => {
    ipcRenderer.send('helix:toggle-orchestration-graph')
  },

  closeOrchestrationGraph: (): void => {
    ipcRenderer.send('helix:close-orchestration-graph')
  },

  ensureOllama: (): Promise<{ ok: boolean; status?: string }> =>
    ipcRenderer.invoke('helix:ensure-ollama'),

  setFloatingWindowMode: (mode: 'full' | 'suppressed'): Promise<void> =>
    ipcRenderer.invoke('helix:set-floating-window-mode', mode),

  // Open external URL in default browser
  openExternal: (url: string): void => {
    ipcRenderer.send('helix:open-external', url)
  },
  openManagedBrowserTab: (url: string): Promise<{ session_id: string; url: string }> =>
    ipcRenderer.invoke('helix:open-managed-browser-tab', url),

  // Request/response operations
  getSettings: (): Promise<unknown> =>
    ipcRenderer.invoke('helix:get-settings'),

  saveSettings: (settings: object): Promise<void> =>
    ipcRenderer.invoke('helix:save-settings', settings),
  installPlaywrightChromium: (): Promise<{
    installed: boolean
    message: string
    output: string
  }> => ipcRenderer.invoke('helix:install-playwright-chromium'),
  getElevationStatus: (): Promise<{ platform: string; isElevated: boolean; canElevate: boolean }> =>
    ipcRenderer.invoke('helix:get-elevation-status'),
  relaunchElevated: (): Promise<{ ok: boolean; alreadyElevated?: boolean; cancelled?: boolean; error?: string }> =>
    ipcRenderer.invoke('helix:relaunch-elevated'),

  getDeveloperTerminalStatus: () =>
    ipcRenderer.invoke('helix:developer-terminal-status'),
  startDeveloperTerminal: (options: {
    project_id: string
    shell: 'powershell' | 'cmd' | 'bash'
    cols: number
    rows: number
  }) => ipcRenderer.invoke('helix:developer-terminal-start', options),
  writeDeveloperTerminal: (sessionId: string, data: string) =>
    ipcRenderer.invoke('helix:developer-terminal-write', sessionId, data),
  closeDeveloperTerminal: (sessionId: string) =>
    ipcRenderer.invoke('helix:developer-terminal-close', sessionId),
  onDeveloperTerminalData: (fn: (event: { session_id: string; data: string }) => void) =>
    createEventListener('helix:developer-terminal-data', fn),
  onDeveloperTerminalExit: (
    fn: (event: { session_id: string; exit_code: number | null; signal: string | null }) => void,
  ) => createEventListener('helix:developer-terminal-exit', fn),

  testTts: (payload?: string | { text?: string; provider?: string; voice_id?: string }): Promise<unknown> =>
    ipcRenderer.invoke('helix:test-tts', payload),

  getMemoryStatus: (): Promise<unknown> =>
    ipcRenderer.invoke('helix:get-memory-status'),
  getModelCatalog: (): Promise<unknown> =>
    ipcRenderer.invoke('helix:get-model-catalog'),
  getProjects: (): Promise<unknown> =>
    ipcRenderer.invoke('helix:get-projects'),
  importProjectFolder: (folderPath: string): Promise<unknown> =>
    ipcRenderer.invoke('helix:import-project-folder', folderPath),
  getProjectFiles: (projectId: string): Promise<unknown> =>
    ipcRenderer.invoke('helix:get-project-files', projectId),
  readProjectFile: (projectId: string, relativePath: string): Promise<unknown> =>
    ipcRenderer.invoke('helix:read-project-file', projectId, relativePath),
  writeProjectFile: (
    projectId: string,
    relativePath: string,
    content: string,
  ): Promise<unknown> =>
    ipcRenderer.invoke('helix:write-project-file', projectId, relativePath, content),
  createProjectEntry: (
    projectId: string,
    relativePath: string,
    entryType: 'file' | 'folder',
  ): Promise<unknown> =>
    ipcRenderer.invoke('helix:create-project-entry', projectId, relativePath, entryType),
  initializeProject: (projectId: string, template: 'blank' | 'custom' | 'python' | 'node' | 'web'): Promise<unknown> =>
    ipcRenderer.invoke('helix:initialize-project', projectId, template),
  importProjectFiles: (projectId: string, targetDirectory: string): Promise<unknown> =>
    ipcRenderer.invoke('helix:import-project-files', projectId, targetDirectory),
  setActiveProject: (projectId: string | null): Promise<unknown> =>
    ipcRenderer.invoke('helix:set-active-project', projectId),
  getProjectGraph: (projectId: string): Promise<unknown> =>
    ipcRenderer.invoke('helix:get-project-graph', projectId),
  saveProjectGraph: (
    projectId: string,
    graph: { nodes: unknown[]; edges: unknown[] },
  ): Promise<unknown> =>
    ipcRenderer.invoke('helix:save-project-graph', projectId, graph),
  getGeneralMemoryGraph: (): Promise<unknown> =>
    ipcRenderer.invoke('helix:get-general-memory-graph'),
  saveGeneralMemoryGraph: (graph: { nodes: unknown[]; edges: unknown[] }): Promise<unknown> =>
    ipcRenderer.invoke('helix:save-general-memory-graph', graph),
  clearMemory: (): Promise<{ cleared: boolean }> =>
    ipcRenderer.invoke('helix:clear-memory'),
  getUserMemories: (): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-user-memories'),
  getUserMemoryProfile: (): Promise<{ summary: string; user_notes: string; updated_at: string }> =>
    ipcRenderer.invoke('helix:get-user-memory-profile'),
  updateUserMemorySummary: (summary: string): Promise<unknown> =>
    ipcRenderer.invoke('helix:update-user-memory-summary', summary),
  updateUserNotes: (notes: string): Promise<unknown> =>
    ipcRenderer.invoke('helix:update-user-notes', notes),
  clearUserMemory: (): Promise<unknown> =>
    ipcRenderer.invoke('helix:clear-user-memory'),
  saveUserMemory: (text: string, category: string): Promise<unknown> =>
    ipcRenderer.invoke('helix:save-user-memory', text, category),
  updateUserMemory: (memoryId: string, text: string, category: string): Promise<unknown> =>
    ipcRenderer.invoke('helix:update-user-memory', memoryId, text, category),
  deleteUserMemory: (memoryId: string): Promise<{ deleted: boolean; memory_id: string }> =>
    ipcRenderer.invoke('helix:delete-user-memory', memoryId),

  getTasks: (): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-tasks'),

  getSubagentProfiles: (): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-subagent-profiles'),

  getSubagentStatus: (): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-subagent-status'),

  getSubagentRoutingOptions: (): Promise<unknown> =>
    ipcRenderer.invoke('helix:get-subagent-routing-options'),

  setSubagentRoute: (
    profileId: string,
    provider: string | null,
    model: string | null,
    keySlot: number | null,
  ): Promise<unknown> =>
    ipcRenderer.invoke('helix:set-subagent-route', {
      profile_id: profileId,
      provider,
      model,
      key_slot: keySlot,
    }),

  createSubagentProfile: (profile: {
    name: string
    role: string
    description: string
    capabilities: string[]
    color: string
    instructions: string
  }): Promise<unknown> =>
    ipcRenderer.invoke('helix:create-subagent-profile', profile),

  updateSubagentProfile: (
    profileId: string,
    profile: {
      name: string
      role: string
      description: string
      capabilities: string[]
      color: string
      instructions: string
    },
  ): Promise<unknown> =>
    ipcRenderer.invoke('helix:update-subagent-profile', {
      ...profile,
      profile_id: profileId,
    }),

  getSubagentChatHistory: (profileId: string): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-subagent-chat-history', profileId),

  getSubagentGroups: (): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-subagent-groups'),

  getSubagentGroupMessages: (groupId: string): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-subagent-group-messages', groupId),

  createSubagentGroup: (name: string, participants: string[]): Promise<unknown> =>
    ipcRenderer.invoke('helix:create-subagent-group', name, participants),

  sendSubagentGroupMessage: (
    groupId: string,
    message: string,
    attachments: Array<{ name: string; mime_type: string; data_base64: string }>,
    mentions: string[],
  ): Promise<unknown> =>
    ipcRenderer.invoke(
      'helix:send-subagent-group-message',
      groupId,
      message,
      attachments,
      mentions,
    ),

  chatWithSubagent: (
    profileId: string,
    message: string,
    attachments: Array<{ name: string; mime_type: string; data_base64: string }> = [],
  ): Promise<unknown> =>
    ipcRenderer.invoke('helix:chat-subagent', profileId, message, attachments),

  getSubagentMemories: (profileId: string): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-subagent-memories', profileId),

  saveSubagentMemory: (
    profileId: string,
    text: string,
    category: string,
  ): Promise<unknown> =>
    ipcRenderer.invoke('helix:save-subagent-memory', profileId, text, category),

  updateSubagentMemory: (
    profileId: string,
    memoryId: string,
    text: string,
    category: string,
  ): Promise<unknown> =>
    ipcRenderer.invoke('helix:update-subagent-memory', profileId, memoryId, text, category),

  deleteSubagentMemory: (profileId: string, memoryId: string): Promise<unknown> =>
    ipcRenderer.invoke('helix:delete-subagent-memory', profileId, memoryId),

  getLlamaServerStatus: (): Promise<unknown> =>
    ipcRenderer.invoke('helix:get-llama-status'),

  startLlamaServer: (model?: string): Promise<unknown> =>
    ipcRenderer.invoke('helix:start-llama-server', model),

  stopLlamaServer: (): Promise<unknown> =>
    ipcRenderer.invoke('helix:stop-llama-server'),

  downloadLlamaServer: (): Promise<unknown> =>
    ipcRenderer.invoke('helix:download-llama-server'),

  downloadGgufModel: (modelId: string): Promise<unknown> =>
    ipcRenderer.invoke('helix:download-gguf-model', modelId),

  getProviders: (): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-providers'),

  getModels: (requirements?: object): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-models', requirements),

  getCapabilities: (): Promise<unknown> =>
    ipcRenderer.invoke('helix:get-capabilities'),

  refreshCapabilities: (): Promise<unknown> =>
    ipcRenderer.invoke('helix:refresh-capabilities'),

  setInstallationProfile: (profile: 'progressive' | 'complete'): Promise<unknown> =>
    ipcRenderer.invoke('helix:set-installation-profile', profile),

  installCapability: (manifest: object): Promise<unknown> =>
    ipcRenderer.invoke('helix:install-capability', manifest),

  cancelCapability: (id: string): Promise<boolean> =>
    ipcRenderer.invoke('helix:cancel-capability', id),

  // Validate an API key — key goes directly to Python, never logged here
  validateKey: (provider: string, slot: number, key: string): Promise<string> =>
    ipcRenderer.invoke('helix:validate-key', provider, slot, key),

  startCopilotLogin: (): Promise<{ device_code: string; user_code: string; verification_uri: string; expires_in: number; interval: number }> =>
    ipcRenderer.invoke('helix:start-copilot-login'),

  pollCopilotLogin: (deviceCode: string): Promise<{ status: string; access_token?: string; has_copilot?: boolean; message?: string }> =>
    ipcRenderer.invoke('helix:poll-copilot-login', deviceCode),

  getKeylessProviderStatus: (): Promise<Record<string, any>> =>
    ipcRenderer.invoke('helix:get-keyless-provider-status'),

  disconnectKeylessProvider: (providerId: string, target?: string): Promise<{ status: string; provider_id?: string; message?: string }> =>
    ipcRenderer.invoke('helix:disconnect-keyless-provider', providerId, target),

  saveCodexAuth: (token: string): Promise<{ status: string; provider_id: string }> =>
    ipcRenderer.invoke('helix:save-codex-auth', token),

  connectCodexDesktop: (): Promise<{ status: string; provider_id?: string; user_info?: Record<string, string | null>; message?: string }> =>
    ipcRenderer.invoke('helix:connect-codex-desktop'),

  refreshCodexDesktopToken: (): Promise<{ status: string; provider_id?: string; message?: string }> =>
    ipcRenderer.invoke('helix:refresh-codex-desktop-token'),

  startOpenCodeServer: (): Promise<{ started: boolean; url?: string; error?: string; already_running?: boolean }> =>
    ipcRenderer.invoke('helix:start-opencode-server'),

  stopOpenCodeServer: (): Promise<{ stopped: boolean; pid?: string; error?: string }> =>
    ipcRenderer.invoke('helix:stop-opencode-server'),

  getOpenCodePairingLink: (): Promise<{ ok: boolean; pairing_url?: string; error?: string }> =>
    ipcRenderer.invoke('helix:get-opencode-pairing-link'),

  connectAntigravity: (): Promise<{ status: string; provider_id?: string; message?: string }> =>
    ipcRenderer.invoke('helix:connect-antigravity'),

  saveCopilotToken: (token: string): Promise<{ status: string; has_copilot_session?: boolean; message?: string; hint?: string }> =>
    ipcRenderer.invoke('helix:save-copilot-token', token),

  refreshKeylessModels: (providerId?: string): Promise<{ status: string; models: Record<string, number> }> =>
    ipcRenderer.invoke('helix:refresh-keyless-models', providerId),

  getSkills: (): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-skills'),

  saveSkill: (skill: object): Promise<unknown> =>
    ipcRenderer.invoke('helix:save-skill', skill),

  deleteSkill: (name: string): Promise<void> =>
    ipcRenderer.invoke('helix:delete-skill', name),

  getMcpServers: (): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-mcp-servers'),

  getWorkflows: (): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-workflows'),

  getWorkflowTools: (): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-workflow-tools'),

  getWorkflowAgents: (): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-workflow-agents'),

  getWorkflowCapabilities: (): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-workflow-capabilities'),

  saveWorkflow: (workflow: object): Promise<unknown> =>
    ipcRenderer.invoke('helix:save-workflow', workflow),

  saveWorkflowSkill: (id: string, triggers?: string[]): Promise<unknown> =>
    ipcRenderer.invoke('helix:save-workflow-skill', id, triggers),

  deleteWorkflow: (id: string): Promise<{ deleted: boolean }> =>
    ipcRenderer.invoke('helix:delete-workflow', id),

  runWorkflow: (id: string, input: string): Promise<{ task_id: string }> =>
    ipcRenderer.invoke('helix:run-workflow', id, input),

  getBrowserExtensionInfo: (): Promise<unknown> =>
    ipcRenderer.invoke('helix:get-browser-extension-info'),

  openBrowserExtensionFolder: (): Promise<void> =>
    ipcRenderer.invoke('helix:open-browser-extension-folder'),

  copyTextToClipboard: (text: string): Promise<void> =>
    ipcRenderer.invoke('helix:copy-text-to-clipboard', text),

  getClipboardHistory: (): Promise<unknown[]> =>
    ipcRenderer.invoke('helix:get-clipboard-history'),

  getClipboardMonitoring: (): Promise<boolean> =>
    ipcRenderer.invoke('helix:get-clipboard-monitoring'),

  setClipboardMonitoring: (enabled: boolean): Promise<void> =>
    ipcRenderer.invoke('helix:set-clipboard-monitoring', enabled),

  clearClipboardHistory: (): Promise<void> =>
    ipcRenderer.invoke('helix:clear-clipboard-history'),

  restoreClipboardItem: (id: string): Promise<void> =>
    ipcRenderer.invoke('helix:restore-clipboard-item', id),

  checkForUpdates: (): Promise<{ status: string; version: string }> =>
    ipcRenderer.invoke('helix:updater-check'),

  downloadUpdate: (): Promise<void> =>
    ipcRenderer.invoke('helix:updater-download'),

  installUpdate: (): Promise<void> =>
    ipcRenderer.invoke('helix:updater-install'),

  // Event subscriptions (return cleanup function)
  onAgentMessage: (fn: (msg: unknown) => void): (() => void) =>
    createEventListener('helix:agent-message', fn),

  onAgentUpdate: (fn: (event: unknown) => void): (() => void) =>
    createEventListener('helix:agent_update', fn),

  onVoiceCaptureStarted: (fn: () => void): (() => void) =>
    createEventListener('helix:voice_capture_started', fn),

  onVoiceCaptureStopped: (fn: () => void): (() => void) =>
    createEventListener('helix:voice_capture_stopped', fn),

  voiceSend: (message: { type: string; payload: Record<string, unknown> }): Promise<boolean> =>
    ipcRenderer.invoke('helix:voice-send', message),

  setLiveVoiceMode: (enabled: boolean, suppressed = false): Promise<boolean> =>
    ipcRenderer.invoke('helix:set-live-voice-mode', enabled, suppressed),

  onVoiceEvent: (fn: (event: { type: string; payload: Record<string, unknown> }) => void): (() => void) =>
    createEventListener('helix:voice-event', fn),

  onTaskUpdate: (fn: (task: unknown) => void): (() => void) =>
    createEventListener('helix:task-update', fn),

  onStatusUpdate: (fn: (status: unknown) => void): (() => void) =>
    createEventListener('helix:status-update', fn),

  onFallbackEvent: (fn: (event: unknown) => void): (() => void) =>
    createEventListener('helix:fallback-event', fn),

  onBrowserProgress: (fn: (event: unknown) => void): (() => void) =>
    createEventListener('helix:browser_progress', fn),

  onBrowserFrame: (fn: (event: unknown) => void): (() => void) =>
    createEventListener('helix:browser_frame', fn),
  // Computer Use Runtime (independiente de Browser Use / Playwright)
  computerRuntimeStart: (payload?: unknown): Promise<unknown> =>
    ipcRenderer.invoke('helix:computer-runtime-start', payload ?? {}),
  computerRuntimePerform: (request: unknown): Promise<unknown> =>
    ipcRenderer.invoke('helix:computer-runtime-perform', request),
  computerRuntimeCancel: (reason?: string): Promise<unknown> =>
    ipcRenderer.invoke('helix:computer-runtime-cancel', { reason: reason ?? 'ESC (renderer)' }),
  computerRuntimeStop: (reason?: string): Promise<unknown> =>
    ipcRenderer.invoke('helix:computer-runtime-stop', { reason: reason ?? 'Salir' }),
  computerRuntimeStatus: (): Promise<unknown> =>
    ipcRenderer.invoke('helix:computer-runtime-status'),
  computerRuntimeScreenshot: (payload?: unknown): Promise<unknown> =>
    ipcRenderer.invoke('helix:computer-runtime-screenshot', payload ?? {}),
  computerRuntimeOcr: (): Promise<unknown> =>
    ipcRenderer.invoke('helix:computer-runtime-ocr'),
  computerRuntimeAccessibilityTree: (payload?: unknown): Promise<unknown> =>
    ipcRenderer.invoke('helix:computer-runtime-accessibility-tree', payload ?? {}),
  onComputerRuntimeEvent: (fn: (event: unknown) => void): (() => void) =>
    createEventListener('helix:computer-runtime-event', fn),

  onModelRequest: (fn: (request: unknown) => void): (() => void) =>
    createEventListener('helix:model_request', fn),

  onToolRoutingKpi: (fn: (event: unknown) => void): (() => void) =>
    createEventListener('helix:tool-routing-kpi', fn),

  onConfirmationRequest: (fn: (req: unknown) => void): (() => void) =>
    createEventListener('helix:confirmation-request', fn),

  onConfirmationResolved: (fn: (request: { request_id: string }) => void): (() => void) =>
    createEventListener('helix:confirmation-resolved', fn),

  onUserQuestion: (fn: (question: unknown) => void): (() => void) =>
    createEventListener('helix:user-question', fn),

  onUserQuestionResolved: (fn: (payload: unknown) => void): (() => void) =>
    createEventListener('helix:user-question-resolved', fn),

  onSubagentDirectMessage: (fn: (message: unknown) => void): (() => void) =>
    createEventListener('helix:subagent_direct_message', fn),

  onError: (fn: (err: unknown) => void): (() => void) =>
    createEventListener('helix:error', fn),

  onProviderUpdate: (fn: (providers: unknown) => void): (() => void) =>
    createEventListener('helix:provider-update', fn),

  onHandLandmarks: (fn: (landmarks: unknown) => void): (() => void) =>
    createEventListener('helix:hand-landmarks', fn),

  onSettingsApplied: (fn: (settings: unknown) => void): (() => void) =>
    createEventListener('helix:settings-applied', fn),

  onShowTasks: (fn: () => void): (() => void) =>
    createEventListener('helix:show-tasks', fn),

  onClipboardHistoryChanged: (fn: (items: unknown[]) => void): (() => void) =>
    createEventListener('helix:clipboard-history-changed', fn),

  onClipboardMonitoringChanged: (fn: (enabled: boolean) => void): (() => void) =>
    createEventListener('helix:clipboard-monitoring-changed', fn),

  onUpdaterStatus: (fn: (status: unknown) => void): (() => void) =>
    createEventListener('helix:updater-status', fn),
  onCapabilityDownloadProgress: (fn: (progress: unknown) => void): (() => void) =>
    createEventListener('helix:capability-download-progress', fn),
  onOAuthCallback: (fn: (url: string) => void): (() => void) =>
    createEventListener('helix:oauth-callback', fn),
  getAppVersion: (): Promise<string> => ipcRenderer.invoke('helix:app-version'),
  createMobilePairing: (): Promise<{
    version: 1 | 2
    host: string
    sshPort: number
    remoteWsPort: number
    token: string
    expiresAt: string
    relayWssUrl?: string
    requiresDeviceApproval?: boolean
  }> => ipcRenderer.invoke('helix:create-mobile-pairing'),
  getMobileRelayUrl: (): Promise<string> => ipcRenderer.invoke('helix:get-mobile-relay-url'),
  setMobileRelayUrl: (url: string): Promise<string> => ipcRenderer.invoke('helix:set-mobile-relay-url', url),
  getMobileWorkerUrl: (): Promise<string> => ipcRenderer.invoke('helix:get-mobile-worker-url'),
  setMobileWorkerUrl: (url: string): Promise<string> => ipcRenderer.invoke('helix:set-mobile-worker-url', url),
  getMobileRelayStatus: (): Promise<{ configured: boolean; connected: boolean }> =>
    ipcRenderer.invoke('helix:get-mobile-relay-status'),
  getMobileDevices: (): Promise<Array<{ device_id: string; device_name: string; created_at: number }>> =>
    ipcRenderer.invoke('helix:get-mobile-devices'),
  revokeMobileDevice: (deviceId: string): Promise<void> =>
    ipcRenderer.invoke('helix:revoke-mobile-device', deviceId),
  getAdminStatus: (): Promise<{ configured: boolean; authenticated: boolean }> =>
    ipcRenderer.invoke('helix:admin-status'),
  validateAdmin: (accessToken: string): Promise<{ authenticated: boolean }> =>
    ipcRenderer.invoke('helix:admin-validate', accessToken),
  getAdminConfig: (accessToken: string): Promise<unknown> =>
    ipcRenderer.invoke('helix:admin-config', accessToken),
  saveAdminConfig: (accessToken: string, config: object): Promise<unknown> =>
    ipcRenderer.invoke('helix:admin-save-config', accessToken, config),
  createVersionBackup: (accessToken: string, version: string): Promise<unknown> =>
    ipcRenderer.invoke('helix:admin-backup', accessToken, version),
  getAdminLogs: (accessToken: string): Promise<{ success: boolean; logs: string[]; logPath: string; agentLogPath?: string; totalCount: number }> =>
    ipcRenderer.invoke('helix:admin-logs', accessToken),
  clearAdminLogs: (accessToken: string): Promise<{ success: boolean }> =>
    ipcRenderer.invoke('helix:admin-clear-logs', accessToken),
  openCodePreview: (payload: { html: string; title?: string }): Promise<{ success: boolean; error?: string }> =>
    ipcRenderer.invoke('helix:open-code-preview', payload),
  runSandboxCode: (payload: { language: string; code: string; timeoutMs?: number }): Promise<{
    exitCode: number
    stdout: string
    stderr: string
    durationMs: number
    language: string
    timedOut: boolean
    error?: string
  }> => ipcRenderer.invoke('helix:run-sandbox-code', payload),
})
