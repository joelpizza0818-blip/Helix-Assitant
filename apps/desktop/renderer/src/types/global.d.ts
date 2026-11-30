// Global type declarations for the HELIX preload bridge
// This is injected by electron/preload.ts via contextBridge

/// <reference types="vite/client" />

import type { ModelCatalog } from '../services/modelCatalogService'

export {}

declare global {
  interface Window {
    helix: HelixAPI
  }
}

export type KeylessProviderState =
  | 'connected'
  | 'disconnected'
  | 'pending'
  | 'expired'
  | 'error'
  | 'unsupported'

export interface KeylessCopilotStatus {
  provider_id: 'copilot'
  name?: string
  state: KeylessProviderState
  authenticated: boolean
  connected: boolean
  account?: string | null
  detail?: string
  hint?: string
  error_code?: string | null
  plan?: string | null
  avatar_url?: string | null
  models_count?: number
  models?: string[]
}

export interface KeylessOpenCodeStatus {
  provider_id: 'opencode'
  name?: string
  state: KeylessProviderState
  running: boolean
  url?: string
  version?: string | null
  models_count?: number
  credentials?: Array<{
    id?: string
    integration?: string | null
    label?: string | null
    active?: boolean
  }>
  accounts?: Array<{ integration?: string | null; label?: string | null }>
  detail?: string
  hint?: string
}

export interface KeylessClaudeCodeStatus {
  provider_id: 'claude_code'
  name?: string
  state: KeylessProviderState
  running: boolean
  url?: string
  cli_installed?: boolean
  credentials?: boolean
  models_count?: number
  detail?: string
  hint?: string
}

export interface KeylessCodexStatus {
  provider_id: 'openai_codex'
  name?: string
  state: KeylessProviderState
  authenticated: boolean
  connected: boolean
  account?: string | null
  detail?: string
  hint?: string
  error_code?: string | null
  auth_mode?: 'chatgpt' | 'apikey' | string | null
  expires_in?: number | null
  user_info?: {
    name?: string | null
    email?: string | null
    picture?: string | null
    sub?: string | null
  } | null
  codex_desktop_installed?: boolean
  has_manual_token?: boolean
  models_count?: number
}

export interface KeylessAntigravityStatus {
  provider_id: 'antigravity'
  name?: string
  state: KeylessProviderState
  running: boolean
  models_count?: number
  detail?: string
  hint?: string
}

export interface KeylessProviderStatusMap {
  copilot?: KeylessCopilotStatus
  opencode?: KeylessOpenCodeStatus
  claude_code?: KeylessClaudeCodeStatus
  openai_codex?: KeylessCodexStatus
  antigravity?: KeylessAntigravityStatus
}

export interface HelixAPI {
  requestAgent: (type: string, payload?: unknown) => Promise<unknown>
  sendMessage: (payload: {
    text: string
    conversation_id: string
    conversation_history: Array<{ role: 'user' | 'assistant'; content: string }>
    attachments?: ChatAttachment[]
  }) => Promise<void>
  cancelTask: (taskId: string) => void
  pauseTask: (taskId: string) => void
  resumeTask: (taskId: string) => void
  emergencyStop: () => void
  confirmAction: (requestId: string) => void
  rejectAction: (requestId: string) => void
  answerUserQuestion: (requestId: string, key: string, text?: string) => void
  quit: () => void
  openToolbox: () => void
  openAgentPanel: () => void
  toggleOrchestrationGraph: () => void
  closeOrchestrationGraph: () => void
  ensureOllama?: () => Promise<{ ok: boolean; status?: string }>
  setFloatingWindowMode: (mode: 'full' | 'suppressed') => Promise<void>
  openExternal: (url: string) => void
  openManagedBrowserTab: (url: string) => Promise<{ session_id: string; url: string }>
  getAppVersion: () => Promise<string>
  createMobilePairing: () => Promise<MobilePairingInvitation>
  getMobileRelayUrl: () => Promise<string>
  setMobileRelayUrl: (url: string) => Promise<string>
  getMobileWorkerUrl: () => Promise<string>
  setMobileWorkerUrl: (url: string) => Promise<string>
  getMobileRelayStatus: () => Promise<MobileRelayStatus>
  getMobileDevices: () => Promise<MobileDevice[]>
  revokeMobileDevice: (deviceId: string) => Promise<void>
  getMobilePairings?: () => Promise<MobilePairingRequest[]>
  resolveMobilePairing?: (requestId: string, approved: boolean) => Promise<void>
  getMobileTextRequests?: () => Promise<MobileTextRequest[]>
  resolveMobileTextRequest?: (requestId: string, approved: boolean) => Promise<void>
  onMobilePairingRequest?: (fn: (request: MobilePairingRequest) => void) => () => void
  onMobileTextRequest?: (fn: (request: MobileTextRequest) => void) => () => void
  onMobileRelayStatus?: (fn: (status: MobileRelayStatus) => void) => () => void

  getSettings: () => Promise<HelixSettings>
  saveSettings: (settings: Partial<HelixSettings>) => Promise<void>
  installPlaywrightChromium: () => Promise<{
    installed: boolean
    message: string
    output: string
  }>
  getDeveloperTerminalStatus: () => Promise<DeveloperTerminalStatus>
  startDeveloperTerminal: (options: {
    project_id: string
    shell: DeveloperTerminalShell
    cols: number
    rows: number
  }) => Promise<{ session_id: string }>
  writeDeveloperTerminal: (sessionId: string, data: string) => Promise<void>
  closeDeveloperTerminal: (sessionId: string) => Promise<void>
  onDeveloperTerminalData: (fn: (event: DeveloperTerminalDataEvent) => void) => () => void
  onDeveloperTerminalExit: (fn: (event: DeveloperTerminalExitEvent) => void) => () => void
  testTts: (payload?: string | { text?: string; provider?: string; voice_id?: string }) => Promise<TtsTestResult>
  getMemoryStatus: () => Promise<MemoryStatus>
  getProjects: () => Promise<ProjectRegistry>
  importProjectFolder: (folderPath: string) => Promise<ProjectRegistry>
  getProjectFiles: (projectId: string) => Promise<ProjectFilesResult>
  readProjectFile: (projectId: string, relativePath: string) => Promise<ProjectFileContent>
  writeProjectFile: (
    projectId: string,
    relativePath: string,
    content: string,
  ) => Promise<{ relative_path: string; saved: boolean }>
  createProjectEntry: (
    projectId: string,
    relativePath: string,
    entryType: 'file' | 'folder',
  ) => Promise<ProjectFilesResult>
  initializeProject: (projectId: string, template: 'blank' | 'custom' | 'python' | 'node' | 'web') => Promise<unknown>
  importProjectFiles: (projectId: string, targetDirectory: string) => Promise<ProjectFilesResult>
  setActiveProject: (projectId: string | null) => Promise<{ active_project_id: string | null }>
  getProjectGraph: (projectId: string) => Promise<ProjectGraph>
  saveProjectGraph: (
    projectId: string,
    graph: Pick<ProjectGraph, 'nodes' | 'edges'>,
  ) => Promise<ProjectGraph>
  getGeneralMemoryGraph: () => Promise<ProjectGraph>
  saveGeneralMemoryGraph: (
    graph: Pick<ProjectGraph, 'nodes' | 'edges'>,
  ) => Promise<ProjectGraph>
  clearMemory: () => Promise<{ cleared: boolean }>
  getUserMemories: () => Promise<UserMemory[]>
  getUserMemoryProfile: () => Promise<UserMemoryProfile>
  updateUserMemorySummary: (summary: string) => Promise<UserMemoryProfile>
  updateUserNotes: (notes: string) => Promise<UserMemoryProfile>
  clearUserMemory: () => Promise<UserMemoryProfile>
  saveUserMemory: (text: string, category: UserMemory['category']) => Promise<UserMemory>
  updateUserMemory: (memoryId: string, text: string, category: UserMemory['category']) => Promise<UserMemory>
  deleteUserMemory: (memoryId: string) => Promise<{ deleted: boolean; memory_id: string }>
  getTasks: () => Promise<TaskDefinition[]>
  getSubagentProfiles: () => Promise<AgentProfile[]>
  getSubagentStatus: () => Promise<AgentLifecycleEvent[]>
  getSubagentChatHistory: (profileId: string) => Promise<AgentChatHistoryMessage[]>
  getSubagentGroups: () => Promise<AgentGroup[]>
  getSubagentGroupMessages: (groupId: string) => Promise<AgentGroupMessage[]>
  createSubagentGroup: (name: string, participants: string[]) => Promise<AgentGroup>
  sendSubagentGroupMessage: (
    groupId: string,
    message: string,
    attachments: AgentChatAttachment[],
    mentions: string[],
  ) => Promise<AgentGroupMessage>
  getSubagentRoutingOptions: () => Promise<AgentRoutingOptions>
  createSubagentProfile: (profile: AgentProfileDraft) => Promise<AgentProfile>
  updateSubagentProfile: (profileId: string, profile: AgentProfileDraft) => Promise<AgentProfile>
  setSubagentRoute: (
    profileId: string,
    provider: string | null,
    model: string | null,
    keySlot: number | null,
  ) => Promise<AgentProfile>
  chatWithSubagent: (
    profileId: string,
    message: string,
    attachments?: AgentChatAttachment[],
  ) => Promise<AgentChatResponse>
  getSubagentMemories: (profileId: string) => Promise<UserMemory[]>
  saveSubagentMemory: (
    profileId: string,
    text: string,
    category: UserMemory['category'],
  ) => Promise<UserMemory>
  updateSubagentMemory: (
    profileId: string,
    memoryId: string,
    text: string,
    category: UserMemory['category'],
  ) => Promise<UserMemory>
  deleteSubagentMemory: (
    profileId: string,
    memoryId: string,
  ) => Promise<{ deleted: boolean; memory_id: string }>
  getLlamaServerStatus: () => Promise<LlamaServerStatus>
  startLlamaServer: (model?: string) => Promise<LlamaServerActionResult>
  stopLlamaServer: () => Promise<LlamaServerActionResult>
  downloadLlamaServer: () => Promise<LlamaServerDownloadResult>
  downloadGgufModel: (modelId: string) => Promise<LlamaModelDownloadResult>
  getProviders: () => Promise<ProviderStatus[]>
  getModels: (requirements?: Partial<ModelRequirements>) => Promise<ModelDefinition[]>
  getModelCatalog: () => Promise<ModelCatalog>
  getCapabilities: () => Promise<CapabilitySnapshot>
  refreshCapabilities: () => Promise<CapabilitySnapshot>
  setInstallationProfile: (profile: InstallationProfile) => Promise<CapabilitySnapshot>
  installCapability: (manifest: CapabilityPackManifest) => Promise<CapabilityPackState>
  cancelCapability: (id: string) => Promise<boolean>
  validateKey: (provider: ProviderID, slot: KeySlot, key: string) => Promise<KeyHealth>
  startCopilotLogin: () => Promise<{
    device_code: string
    user_code: string
    verification_uri: string
    verification_uri_complete?: string
    expires_in: number
    interval: number
    retry_after?: number
    status?: string
    message?: string
  }>
  pollCopilotLogin: (deviceCode: string) => Promise<{
    status: string
    access_token?: string
    has_copilot?: boolean
    retry_after?: number
    interval?: number
    account?: { login?: string | null; name?: string | null } | null
    message?: string
    warning?: string | null
  }>
  getKeylessProviderStatus: () => Promise<KeylessProviderStatusMap>
  disconnectKeylessProvider: (
    providerId: string,
    target?: string,
  ) => Promise<{ status: string; provider_id?: string; message?: string }>
  saveCodexAuth: (token: string) => Promise<{ status: string; provider_id: string; message?: string }>
  connectCodexDesktop: () => Promise<{
    status: string
    provider_id?: string
    user_info?: { name?: string | null; email?: string | null; picture?: string | null; sub?: string | null }
    message?: string
    hint?: string
  }>
  refreshCodexDesktopToken: () => Promise<{ status: string; provider_id?: string; message?: string; hint?: string }>
  startOpenCodeServer: () => Promise<{
    started: boolean
    url?: string
    error?: string
    message?: string
    version?: string | null
    already_running?: boolean
  }>
  stopOpenCodeServer: () => Promise<{ stopped: boolean; error?: string; message?: string; reason?: string }>
  getOpenCodePairingLink: () => Promise<{
    ok: boolean
    pairing_url?: string
    error?: string
    expires_in?: number
    single_use?: boolean
    url?: string
  }>
  connectAntigravity: () => Promise<{ status: string; provider_id?: string; message?: string }>
  saveCopilotToken: (token: string) => Promise<{
    status: string
    has_copilot_session?: boolean
    message?: string
    hint?: string
  }>
  refreshKeylessModels: (
    providerId?: string,
  ) => Promise<{ status: string; models: Record<string, number> }>
  getSkills: () => Promise<SkillSummary[]>
  saveSkill: (skill: SkillDraft) => Promise<SkillSummary>
  deleteSkill: (name: string) => Promise<void>
  getMcpServers: () => Promise<MCPServerStatus[]>
  getWorkflows: () => Promise<WorkflowDefinition[]>
  getWorkflowTools: () => Promise<WorkflowToolOption[]>
  getWorkflowAgents: () => Promise<AgentProfile[]>
  getWorkflowCapabilities: () => Promise<WorkflowCapabilityOption[]>
  saveWorkflow: (workflow: WorkflowDefinition) => Promise<WorkflowDefinition>
  saveWorkflowSkill: (id: string, triggers?: string[]) => Promise<SkillSummary>
  deleteWorkflow: (id: string) => Promise<{ deleted: boolean }>
  runWorkflow: (id: string, input: string) => Promise<{ task_id: string }>

  voiceSend: (message: { type: string; payload: Record<string, unknown> }) => Promise<boolean>
  onVoiceEvent: (fn: (event: { type: string; payload: Record<string, unknown> }) => void) => () => void
  setLiveVoiceMode: (enabled: boolean, suppressed?: boolean) => Promise<boolean>

  onAgentMessage: (fn: (msg: AgentMessage) => void) => () => void
  onAgentUpdate: (fn: (event: AgentLifecycleEvent) => void) => () => void
  onVoiceCaptureStarted: (fn: () => void) => () => void
  onVoiceCaptureStopped: (fn: () => void) => () => void
  onTaskUpdate: (fn: (task: TaskDefinition) => void) => () => void
  onStatusUpdate: (fn: (status: AgentStatusUpdate) => void) => () => void
  onFallbackEvent: (fn: (event: FallbackEvent) => void) => () => void
  onBrowserProgress: (fn: (event: BrowserProgressEvent) => void) => () => void
  onBrowserFrame: (fn: (event: BrowserFrameEvent) => void) => () => void
  getElevationStatus: () => Promise<{ platform: string; isElevated: boolean; canElevate: boolean }>
  relaunchElevated: () => Promise<{ ok: boolean; alreadyElevated?: boolean; cancelled?: boolean; error?: string }>
  computerRuntimeStart: (payload?: unknown) => Promise<unknown>
  computerRuntimePerform: (request: unknown) => Promise<ComputerRuntimeResult>
  computerRuntimeCancel: (reason?: string) => Promise<unknown>
  computerRuntimeStop: (reason?: string) => Promise<unknown>
  computerRuntimeStatus: () => Promise<unknown>
  computerRuntimeScreenshot: (payload?: unknown) => Promise<unknown>
  computerRuntimeOcr: () => Promise<unknown>
  computerRuntimeAccessibilityTree: (payload?: unknown) => Promise<unknown>
  onComputerRuntimeEvent: (fn: (event: ComputerRuntimeEvent) => void) => () => void
  onModelRequest: (fn: (request: ModelRequestEvent) => void) => () => void
  onToolRoutingKpi: (fn: (event: ToolRoutingKpi) => void) => () => void
  onConfirmationRequest: (fn: (req: ConfirmationRequest) => void) => () => void
  onConfirmationResolved: (fn: (request: { request_id: string }) => void) => () => void
  onUserQuestion: (fn: (question: UserQuestion) => void) => () => void
  onUserQuestionResolved: (fn: (payload: { request_id: string; status?: string }) => void) => () => void
  onSubagentDirectMessage: (fn: (message: AgentDirectMessage) => void) => () => void
  onError: (fn: (err: AgentError) => void) => () => void
  onProviderUpdate: (fn: (providers: ProviderStatus[]) => void) => () => void
  onHandLandmarks: (fn: (landmarks: HandLandmarkEvent) => void) => () => void
  onSettingsApplied: (fn: (settings: HelixSettings) => void) => () => void
  onShowTasks: (fn: () => void) => () => void
  dismissConfirmationToast: (requestId: string) => void
  getBrowserExtensionInfo: () => Promise<BrowserExtensionInfo>
  openBrowserExtensionFolder: () => Promise<void>
  copyTextToClipboard: (text: string) => Promise<void>
  getClipboardHistory: () => Promise<ClipboardHistoryItem[]>
  getClipboardMonitoring: () => Promise<boolean>
  setClipboardMonitoring: (enabled: boolean) => Promise<void>
  clearClipboardHistory: () => Promise<void>
  restoreClipboardItem: (id: string) => Promise<void>
  onClipboardHistoryChanged: (fn: (items: ClipboardHistoryItem[]) => void) => () => void
  onClipboardMonitoringChanged: (fn: (enabled: boolean) => void) => () => void
  checkForUpdates: () => Promise<{ status: string; version: string }>
  downloadUpdate: () => Promise<void>
  installUpdate: () => Promise<void>
  onUpdaterStatus: (fn: (status: unknown) => void) => () => void
  onCapabilityDownloadProgress: (fn: (progress: CapabilityDownloadProgress) => void) => () => void
  onOAuthCallback: (fn: (url: string) => void) => () => void
  getAdminStatus: () => Promise<{ configured: boolean; authenticated: boolean }>
  validateAdmin: (accessToken: string) => Promise<{ authenticated: boolean }>
  getAdminConfig: (accessToken: string) => Promise<AdminConfig>
  saveAdminConfig: (accessToken: string, config: AdminConfig) => Promise<AdminConfig>
  createVersionBackup: (accessToken: string, version: string) => Promise<AdminBackup>
  getAdminLogs: (accessToken: string) => Promise<{ success: boolean; logs: string[]; logPath: string; agentLogPath?: string; totalCount: number }>
  clearAdminLogs: (accessToken: string) => Promise<{ success: boolean }>
  openCodePreview: (payload: { html: string; title?: string }) => Promise<{ success: boolean; error?: string }>
  runSandboxCode: (payload: { language: string; code: string; timeoutMs?: number }) => Promise<{
    exitCode: number
    stdout: string
    stderr: string
    durationMs: number
    language: string
    timedOut: boolean
    error?: string
  }>
}

export interface AdminBackup { version: string; createdAt: string; currentVersion: string | null; synced?: boolean; syncError?: string }

export interface AgentProfile {
  profile_id: string
  name: string
  role: AgentRole
  description: string
  capabilities: string[]
  color: string
  instructions: string
  model_route: {
    provider: string
    model: string
    key_slot: number
  } | null
  allowed_tools: string[]
  max_iterations: number
  memory_enabled: boolean
  created_by: string
  created_at: string
}

export type AgentRole = 'planning' | 'coding' | 'automation' | 'research' | 'analysis' | 'general'

export interface AgentProfileDraft {
  name: string
  role: AgentRole
  description: string
  capabilities: string[]
  color: string
  instructions: string
  allowed_tools: string[]
  max_iterations: number
  memory_enabled: boolean
}

export interface AgentRoutingOptions {
  providers: Array<{
    id: string
    name: string
    key_slots: number[]
    no_key_required?: boolean
  }>
  models: Array<{
    id: string
    name: string
    provider: string
    access_type?: string
  }>
}

export interface AgentChatResponse {
  profile_id: string
  name: string
  color: string
  response: string
}

export interface AgentChatAttachment {
  name: string
  mime_type: string
  data_base64: string
}

export interface AgentChatHistoryMessage {
  role: 'user' | 'assistant'
  content: string
  image_mime_type?: string
  image_data_base64?: string
}

export interface AgentGroup {
  group_id: string
  name: string
  members: string[]
  created_at: string
  message_count?: number
}

export interface AgentGroupMessage {
  message_id: string
  group_id: string
  sender_id: string
  sender_name: string
  role: 'user' | 'assistant'
  content: string
  mentions: string[]
  attachments: Array<AgentChatAttachment & { size?: number }>
  created_at: string
}

export interface MobilePairingInvitation {
  version: 1 | 2
  host: string
  sshPort: number
  remoteWsPort: number
  token: string
  expiresAt: string
  relayWssUrl?: string
  requiresDeviceApproval?: boolean
}

export interface MobileDevice {
  device_id: string
  device_name: string
  created_at: number
}

export interface MobilePairingRequest {
  request_id: string
  device_name: string
}

export interface MobileTextRequest {
  request_id: string
  device_id: string
  device_name: string
  text: string
}

export interface MobileRelayStatus {
  configured: boolean
  connected: boolean
}

export type InstallationProfile = 'progressive' | 'complete'
export type CapabilityPackStatus = 'installed' | 'missing' | 'incompatible' | 'error'
export interface CapabilityPackManifest {
  id: string
  version: string
  capability: string
  format: 'python-plugin'
  requiredForComplete: boolean
  platform: 'win32'
  arch: 'x64' | 'arm64'
  coreVersionRange: string
  sizeBytes: number
  url: string
  sha256: string
  signature: string
}
export interface CapabilityPackState extends CapabilityPackManifest {
  status: CapabilityPackStatus
  installedPath?: string
  error?: string
}
export interface CapabilitySnapshot {
  profile: InstallationProfile
  packs: CapabilityPackState[]
  missingCount: number
  requiredMissingCount: number
  ready: boolean
}

export interface CapabilityDownloadProgress {
  id: string
  receivedBytes: number
  totalBytes: number
  status: 'downloading' | 'installed' | 'failed' | 'canceled'
  error?: string
}
export interface AdminConfig {
  autoUpdate: boolean
  checkIntervalHours: number
  channel: 'stable' | 'beta'
  publicVersion: string
  backups: AdminBackup[]
  synced?: boolean
  syncError?: string
}

export interface TtsTestResult {
  ok: boolean
  provider: string
  fallback_used?: boolean
  error?: string
}

export interface MemoryStatus {
  pgvector_ready: boolean
  provider: 'pgvector' | 'local'
  embedding_model: string
  similarity_threshold: number
  dimensions: number | null
  message: string
}

export interface UserMemory {
  id: string
  text: string
  category: 'preference' | 'fact' | 'project' | 'instruction' | 'general'
  importance: number
  created_at: string
  updated_at: string
}

export interface UserMemoryProfile {
  /** Auto-generated summary of what Helix knows about the user. */
  summary: string
  /** Free-form notes written directly by the user. */
  user_notes: string
  updated_at: string
}

// ── Shared types ──────────────────────────────────────────────────────────────

export type UpdaterStatus =
  | { status: 'checking'; currentVersion: string }
  | { status: 'available'; currentVersion: string; version: string }
  | { status: 'current'; currentVersion: string; version: string }
  | { status: 'downloading'; percent: number; transferred: number; total: number }
  | { status: 'downloaded'; currentVersion: string; version: string }
  | { status: 'error'; message: string }
  | { status: 'unsupported' }

export type ProviderID = 'openai' | 'anthropic' | 'google' | 'groq' | 'openrouter' | 'copilot' | 'opencode' | 'claude_code' | 'openai_codex' | 'custom' | string
// API key pools are expandable; the first three slots are always shown.
export type KeySlot = number
export type KeyHealth = 'healthy' | 'rate_limited' | 'quota_exceeded' | 'billing_exhausted' | 'auth_error' | 'unavailable' | 'unconfigured'
export type AgentStatus = 'idle' | 'busy' | 'listening' | 'executing' | 'waiting_confirmation' | 'error'
export type TaskStatus = 'queued' | 'running' | 'paused' | 'waiting_confirmation' | 'completed' | 'failed' | 'cancelled' | 'retrying'
export type PermissionLevel = 'READ_ONLY' | 'LOW_RISK' | 'MODIFY' | 'EXECUTE' | 'SYSTEM' | 'CRITICAL'

export interface ModelCapabilities {
  text: boolean
  vision: boolean
  audio: boolean
  realtime: boolean
  tool_calling: boolean
  structured_output: boolean
  computer_use: boolean
  browser_use: boolean
  coding: boolean
  reasoning: boolean
  streaming: boolean
  speech_to_text: boolean
  text_to_speech: boolean
  low_latency: boolean
  long_context: boolean
  context_window: number
  cost_tier: 'low' | 'medium' | 'high' | 'premium'
}

export interface ModelDefinition {
  id: string
  provider: ProviderID
  display_name: string
  capabilities: ModelCapabilities
  priority: number
  enabled: boolean
  fallback_group: string
}

export interface ModelRequirements {
  text?: boolean
  vision?: boolean
  audio?: boolean
  computer_use?: boolean
  tool_calling?: boolean
  streaming?: boolean
  coding?: boolean
  reasoning?: boolean
  low_latency?: boolean
}

export interface ProviderStatus {
  id: ProviderID
  name: string
  configured: boolean
  keys: Array<{
    slot: KeySlot
    health: KeyHealth
    configured: boolean
  }>
  models_available: number
}

export interface GgufModelInfo {
  name: string
  path: string
  size_gb: number
  model_id?: string | null
  source?: string
}

export interface LlamaCatalogModel {
  id: string
  repo: string
  filename: string
  display_name: string
  parameters: string
  quantization: string
  size_gb: number
  recommended_ram_gb: number
  category: 'Ligero' | 'Estándar' | 'Medio-alto' | 'Alto'
  url: string
  description: string
}

export interface LlamaServerStatus {
  installed: boolean
  binary_path: string | null
  llama_cpp_installed: boolean
  llama_cpp_path: string | null
  running: boolean
  port: number
  base_url: string
  active_model: string | null
  models_dir: string
  models: GgufModelInfo[]
  scan_errors: string[]
  curated_catalog: LlamaCatalogModel[]
}

export interface LlamaServerActionResult {
  success: boolean
  status: LlamaServerStatus
}

export interface LlamaServerDownloadResult {
  status: string
  done: boolean
  error: string | null
  server_status: LlamaServerStatus
}

export interface LlamaModelDownloadResult extends LlamaServerDownloadResult {
  model_id: string
}

export interface TaskDefinition {
  id: string
  description: string
  status: TaskStatus
  priority: number
  created_at: string
  started_at: string | null
  completed_at: string | null
  current_action: string | null
  logs: TaskLog[]
  cancelled: boolean
  model: string | null
  provider: ProviderID | null
  required_permissions: PermissionLevel[]
  error: string | null
  parent_id?: string | null
  role?: string | null
  name?: string | null
  function?: string | null
  task_type?: string
  is_subagent?: boolean
  profile_id?: string
  interrupted?: boolean
  resume_mode?: string
  workflow_id?: string
  model_requests?: ModelRequestEvent[]
  progress: number
  execution_summary: TaskExecutionSummary
}

export interface TaskLog {
  timestamp: string
  level: 'DEBUG' | 'INFO' | 'WARNING' | 'ERROR'
  message: string
  action: string | null
}

export interface AgentMessage {
  role: 'user' | 'assistant' | 'system' | 'tool'
  content: string
  timestamp: string
  conversation_id?: string
  model?: string
  provider?: ProviderID
  tool_name?: string
  streaming?: boolean
  thinking?: string
  attachments?: ChatAttachment[]
  task_id?: string
}

export interface AgentLifecycleEvent {
  event_type?: string
  agent_id: string
  group_id?: string
  message_id?: string
  sender_id?: string | null
  mentions?: string[]
  error?: string | null
  parent_id?: string | null
  profile_id?: string | null
  name?: string | null
  color?: string | null
  cancellation_reason?: string | null
  retryable?: boolean
  retry_count?: number
  retry_of?: string | null
  role?: string
  status?: string
  task_id?: string | null
  resource?: string | null
  promotion?: string
  progress?: number
  activity?: string
  current_action?: string | null
  created_at?: string
  started_at?: string | null
  completed_at?: string | null
  has_result?: boolean
  failed?: boolean
}

export interface ChatAttachment {
  name: string
  mime_type: string
  size: number
  data_base64: string
}

export interface SkillDraft {
  name: string
  description: string
  triggers: string[]
  tools: string[]
  instructions: string
}

export interface SkillSummary extends SkillDraft {
  version: string
  custom: boolean
  workflow_id?: string
}

export type WorkflowNodeType =
  | 'trigger'
  | 'tool'
  | 'agent'
  | 'capability'
  | 'condition'
  | 'parallel'
  | 'merge'
  | 'output'

export interface WorkflowNode {
  id: string
  type: WorkflowNodeType
  title: string
  x: number
  y: number
  config: Record<string, unknown>
}

export interface WorkflowEdge {
  id: string
  source: string
  target: string
  label: string
}

export interface WorkflowDefinition {
  id: string
  name: string
  description: string
  nodes: WorkflowNode[]
  edges: WorkflowEdge[]
  updated_at?: string
}

export interface WorkflowToolOption {
  name: string
  description: string
  required_capability: string
}

export interface WorkflowCapabilityOption {
  id: string
  description: string
}

export interface StdioMCPServerConfig {
  name: string
  command: string
  enabled: boolean
}

export type LegacyMCPServerConfig = {
  name: string
  command?: string
  enabled?: boolean
} & (
  | { url: string; server_url?: string }
  | { url?: string; server_url: string }
)

export type MCPServerConfig = StdioMCPServerConfig | LegacyMCPServerConfig

export interface MCPServerStatus {
  name: string
  command?: string
  enabled: boolean
  status: 'connected' | 'connecting' | 'error' | 'disabled' | 'pending' | 'unsupported'
  tool_count: number
  error: string | null
}

export interface AgentStatusUpdate {
  status: AgentStatus
  model: string | null
  provider: ProviderID | null
  task_count: number
}

export interface FallbackEvent {
  from_model: string
  to_model: string
  from_provider: ProviderID
  to_provider: ProviderID
  reason: string
  timestamp: string
}

export interface BrowserProgressEvent {
  task_id: string | null
  conversation_id: string
  action: string
  status: 'running' | 'completed' | 'failed'
}

export interface BrowserFrameEvent {
  conversation_id: string
  mime_type: 'image/jpeg'
  image_base64: string
}

export interface ComputerRuntimeEvent {
  kind: 'cursor' | 'pulse' | 'target' | 'frame' | 'card' | 'state'
    | 'warning' | 'status' | 'action_result'
  payload: Record<string, unknown>
  timestamp: string
}

export interface ComputerRuntimeResult {
  ok: boolean
  action: string
  status: string
  session_id?: string
  confidence?: number
  failure_reason?: string
  safe_retry?: boolean
  confirmation_required?: boolean
  content_is_untrusted?: boolean
  target?: Record<string, unknown>
  window?: Record<string, unknown>
  verification?: Record<string, unknown>
  evidence?: Record<string, unknown>
}

export interface ConfirmationRequest {
  id: string
  action: string
  what_will_change: string
  why: string
  level: PermissionLevel
  created_at: string
}

export interface AgentDirectMessage {
  message_id: string
  sender_id: string
  sender_profile_id?: string | null
  sender_name: string
  recipient_id: string
  recipient_agent_id?: string | null
  recipient_name: string
  created_at: string
}

export interface UserQuestionOption {
  key: string
  label: string
  free_text: boolean
}

export interface UserQuestion {
  id: string
  question: string
  options: UserQuestionOption[]
  allow_free_text: boolean
  created_at: string
  origin?: 'main' | 'subagent'
  origin_agent_id?: string | null
  parent_id?: string | null
  profile_id?: string | null
  requires_parent_review?: boolean
}

export interface BrowserExtensionInfo {
  token: string
  port: number
  extensionPath: string
  listening: boolean
  extensionConnected: boolean
  connectionIssue: 'invalid_token' | 'not_detected' | null
  lastPage: { title: string; url: string; captured_at: string } | null
  error: string | null
}

export interface ClipboardHistoryItem {
  id: string
  kind: 'text' | 'image'
  timestamp: string
  text?: string
  dataUrl?: string
}

export interface ModelRequestEvent {
  task_id: string
  request_id: string
  timestamp: string
  attempt: number
  provider: ProviderID
  model: string
  key_slot: number
  status: 'attempting' | 'succeeded' | 'failed'
  input_summary: ModelInputSummary
  error?: { code: string; message: string }
}

export interface ModelInputSummary {
  message_count: number
  roles: string[]
  character_count: number
  image_count: number
  context_labels: string[]
}

export interface TaskExecutionStep {
  id: string
  label: string
  detail: string
  status: 'running' | 'completed' | 'failed'
}

export interface TaskToolCallSummary {
  id?: string
  tool: string
  status: 'succeeded' | 'failed'
  result_summary: string
}

export interface TaskResultSummary {
  status: string
  summary: string
}

export interface TaskExecutionSummary {
  model_input: ModelInputSummary
  context: { labels: string[]; item_count: number }
  steps: TaskExecutionStep[]
  tool_calls: TaskToolCallSummary[]
  progress_label: string
  result: TaskResultSummary | null
}

export interface AgentError {
  code: string
  message: string
  source?: 'camera' | 'microphone' | 'agent_connection'
  provider?: ProviderID
  model?: string
  timestamp: string
  model_requests?: ModelRequestEvent[]
}

export interface ToolRoutingKpi {
  engine: 'v1' | 'v2' | string
  first_submission: boolean
  conversation_id?: string | null
  task_id?: string | null
  phases_ms: { router: number; schema: number; provider: number }
  total_ms: number
  provider_calls: number
  offered_tools: number
  unique_tools?: number
  offered_tool_names?: string[]
  registered_tools?: number
  schema_reduction_pct?: number
  tokens?: { prompt: number | null; completion: number | null; total: number | null }
  routing_metrics?: Record<string, number>
}

export interface HelixSettings {
  voice_enabled: boolean
  activation_phrase_enabled?: boolean
  wake_word: string
  wake_word_provider: 'openwakeword'
  custom_wake_words?: string[]
  wake_word_threshold?: number
  voice_stt_provider?: string
  voice_stt_mode?: 'speed' | 'accuracy'
  voice_tts_provider?: string
  voice_tts_voice?: string
  voice_response_enabled?: boolean
  vad_threshold?: number
  voice_live_silence_ms?: number
  mcp_servers?: MCPServerConfig[]
  camera_enabled: boolean
  camera_device_index: number
  gesture_sensitivity: number
  gesture_mappings?: Record<string, { action: string; label: string; customCommand?: string }>
  gesture_window_sequence_enabled?: boolean
  start_with_windows: boolean
  start_minimized?: boolean
  default_model: string | null
  preferred_provider: ProviderID | null
  fallback_enabled: boolean
  cross_provider_fallback: boolean
  model_request_timeout_seconds?: number
  auto_approve_up_to: 'READ_ONLY' | 'LOW_RISK' | 'MODIFY'
  permissions_mode?: 'ALWAYS_ASK' | 'AUTO_APPROVE' | 'SMART_APPROVAL' | 'ALLOW_ALL'
  cost_preference: 'low' | 'balanced' | 'high'
  speed_preference: 'low' | 'balanced' | 'high'
  quality_preference: 'low' | 'balanced' | 'high'
  log_level: 'DEBUG' | 'INFO' | 'WARNING' | 'ERROR'
  protected_paths: string[]
  protected_apps: string[]
  agent_ws_port: number
  display_index?: number
  screen_capture_interval_ms?: number
  screen_context_enabled?: boolean
  model_decides_screen_vision_enabled?: boolean
  continuous_screen_vision_enabled?: boolean
  continuous_screen_vision_interval_ms?: number
  complex_workflows_enabled?: boolean
  subagents_enabled?: boolean
  subagents_available?: boolean
  ocr_engine?: 'local' | 'windows_media_ocr'
  mouse_move_duration_ms?: number
  keystroke_delay_ms?: number
  pyautogui_fail_safe?: boolean
  shell_type?: 'powershell' | 'cmd' | 'wsl'
  shell_timeout_seconds?: number
  block_elevated_execution?: boolean
  sandbox_enabled?: boolean
  sandbox_mode?: 'restricted' | 'isolated'
  sound_effects_enabled?: boolean
  success_sound_preset?: string
  error_sound_preset?: string
  browser_control_mode?: 'extension' | 'playwright'
  browser_target?: 'isolated' | 'main'
  browser_cdp_endpoint?: string
  browser_engine?: 'chromium' | 'firefox' | 'webkit'
  browser_channel?: 'bundled' | 'chrome' | 'msedge'
  browser_headless?: boolean
  search_provider?: 'google' | 'duckduckgo' | 'bing'
  research_depth?: number
  block_downloads?: boolean
  block_untrusted_domains?: boolean
  always_on_top?: boolean
  floating_ui_mode?: 'full' | 'suppressed'
  global_summon_shortcut?: string
  emergency_stop_shortcut?: string
  custom_models?: ModelDefinition[]
  custom_endpoints?: Array<{ id: string; name: string; baseUrl: string; apiKey?: string; enabled: boolean }>
  hand_commands?: HandCommand[]
  application_memory?: Record<string, unknown>
  memory_context_limit?: number
  memory_compact_threshold?: number
  memory_auto_compaction?: boolean
  embedding_model?: string
  memory_similarity_threshold?: number
  execution_memory_ttl?: 'session' | '30_days' | 'permanent'
  developer_mode_enabled?: boolean
  tool_routing_mode?: 'v1' | 'v2'
  tool_routing_shadow_enabled?: boolean
}

export type DeveloperTerminalShell = 'powershell' | 'cmd' | 'bash'

export interface DeveloperTerminalStatus {
  supported: boolean
  shells: DeveloperTerminalShell[]
  reason?: string
}

export interface DeveloperTerminalDataEvent {
  session_id: string
  data: string
}

export interface DeveloperTerminalExitEvent {
  session_id: string
  exit_code: number | null
  signal: string | null
}

export interface ProjectRegistry {
  active_project_id: string | null
  projects: Array<{
    project_id: string
    name: string
    root_path: string
    created_at: string
  }>
}

export interface ProjectGraph {
  project_id: string
  nodes: ProjectGraphNode[]
  edges: ProjectGraphEdge[]
}

export interface ProjectFilesResult {
  project_id?: string
  entries?: ProjectFileEntry[]
  truncated?: boolean
  canceled?: boolean
}

export interface ProjectFileContent {
  relative_path: string
  content: string
}

export interface ProjectFileEntry {
  name: string
  path: string
  type: 'folder' | 'file'
  children?: ProjectFileEntry[]
}

export interface ProjectGraphNode {
  node_id: string
  type: 'project' | 'memory' | 'technology' | 'decision' | 'problem' | 'solution' | 'task' | 'result' | 'file'
  title: string
  content: string
  color: string
  created_at: string
  origin?: 'file_index' | 'auto_technology' | 'learned'
  relative_path?: string
  x?: number
  y?: number
  expires_at?: string | null
  scope?: string
  session_id?: string | null
  task_id?: string
  outcome?: 'completed' | 'failed' | 'cancelled'
}

export interface ProjectGraphEdge {
  edge_id: string
  source: string
  target: string
  relation: string
  color: string
  origin?: 'auto'
}

export interface HandCommand {
  id: string
  name: string
  action: string
  customCommand?: string
  samples: Array<{ landmarks: number[][]; capturedAt: string }>
  enabled: boolean
}

export interface HandLandmarkEvent {
  camera_index: number
  timestamp: number
  preview_frame?: string
  hands: Array<{
    points: number[][]
    gesture: string | null
    confidence: number
  }>
}
