import fs from 'fs';
import os from 'os';
import path from 'path';
import readline from 'readline';
import { execSync } from 'child_process';
import chalk from 'chalk';
import prompts from 'prompts';
import { AgentClient } from '../client/agent-client';
import {
  EphemeralBrowserBridge,
  findOrCreateBrowserExtensionToken,
} from '../client/ephemeral-browser-bridge';
import { Autocompleter } from './autocomplete';
import { renderHeader, BannerStatusOptions } from './banner';
import { FixedBottomInput, FixedInputAttachment } from './fixed-input';
import { openInteractivePalette, PaletteItem } from './command-palette';
import { extractDiffFromToolPayload, formatCodeDiff, summarizeLongPrompt } from './diff-renderer';
import { openAsciiCallPanel } from './call-panel';
import {
  ORANGE,
  ORANGE_BOLD,
  CYAN,
  CYAN_BOLD,
  GREEN,
  RED,
  RED_BOLD,
  YELLOW,
  YELLOW_BOLD,
  GRAY,
  BOLD,
  DIM,
  highlightMentions,
} from './colors';
import { getUserFacingError } from './userError';
import { handleConfigApiKey, handleShowApiKey } from '../commands/apikey';
import { handleCreateSkill, handleListSkills } from '../commands/skills';
import { handleCreateMcp, handleListMcp, handleMcpDefaults } from '../commands/mcp';
import { handleMicrophoneCommand } from '../commands/mic';
import { handleBrowserCommand } from '../commands/browser';
import { handleSubagentsCommand } from '../commands/subagents';
import type { ConfirmationRequest, HelixSettings } from '../client/types';
import { formatTerminalMarkdown } from './markdown';
import { handleCapabilities, handleProviders, handleSettings } from '../commands/diagnostics';
import { renderJpegAsAscii } from './browser-ascii';
import { handleModelCommand } from '../commands/model';
import { handleMemoryCommand } from '../commands/memory';
import type { CollaborationAgent } from './ascii-nucleus';

export interface ReplOptions {
  wsUrl: string;
  wsToken?: string;
  plain?: boolean;
}

export function buildBooleanSettingsItems(settings: HelixSettings): PaletteItem[] {
  const labels: Record<string, string> = {
    camera_enabled: 'Camera / hand tracking',
    screen_context_enabled: 'On-demand screen capture',
    model_decides_screen_vision_enabled: 'Model-controlled screen vision',
    continuous_screen_vision_enabled: 'Continuous screen vision · provider quota',
    sandbox_enabled: 'Command sandbox',
    tool_verification_enabled: 'Tool verification',
    block_downloads: 'Block file downloads',
    block_untrusted_domains: 'Block untrusted domains',
    voice_enabled: 'Microphone',
    subagents_enabled: 'Subagents',
  };
  return Object.entries(settings)
    .filter(([key, value]) => typeof value === 'boolean' && !/key|token|secret|password|auth/i.test(key))
    .sort(([left], [right]) => left.localeCompare(right))
    .map(([key, value]) => ({
      id: `setting:${key}`,
      section: 'Agent settings',
      label: labels[key] || key.replace(/_/g, ' '),
      rightText: value ? 'on' : 'off',
    }));
}

export class HelixRepl {
  private rl: readline.Interface | null = null;
  private client: AgentClient;
  private autocompleter: Autocompleter;
  private conversationId: string;
  private conversationHistory: Array<{ role: 'user' | 'assistant'; content: string }> = [];
  private voiceEnabled: boolean = true;
  private isCapturingVoice: boolean = false;
  private currentModel: string | null = null;
  private currentProvider: string = 'auto';
  private activeTaskId: string | null = null;
  private activeTasksCount: number = 0;
  private isProcessingPrompt: boolean = false;
  private plain: boolean = false;
  private browserLiveViewEnabled: boolean = false;
  private activeVoiceSessionId: string | null = null;
  private asciiCallPanelOpen: boolean = false;
  private activeVoiceConfirmationId: string | null = null;
  private fixedInput: FixedBottomInput | null = null;
  private pendingAttachments: FixedInputAttachment[] = [];
  private thoughtsEnabled: boolean = true;
  private toolRoutingMode: 'v1' | 'v2' = 'v2';
  private toolRoutingShadowEnabled: boolean = true;
  private sidebarOpen: boolean = false;
  private totalTokens: number = 0;
  private compactedCount: number = 0;
  private lastDiff: string | null = null;
  private goalActive: boolean = false;
  private goalPaused: boolean = false;
  private streamingTaskId: string | null = null;
  private streamingBuffer: string = '';
  private browserBridge: EphemeralBrowserBridge | null = null;
  private startupFailed: boolean = false;

  constructor(private options: ReplOptions) {
    this.conversationId = `cli_conv_${Date.now()}_${Math.random().toString(36).substring(2, 7)}`;
    this.plain = Boolean(options.plain);
    this.client = new AgentClient({
      wsUrl: options.wsUrl,
      wsToken: options.wsToken,
    });
    this.autocompleter = new Autocompleter(this.client);
  }

  public async start(): Promise<void> {
    this._setupClientEvents();
    const extToken = findOrCreateBrowserExtensionToken();
    this.browserBridge = new EphemeralBrowserBridge(extToken, (snapshot) => {
      this.client.send('BROWSER_PAGE_UPDATE', snapshot);
    });
    await this.browserBridge.start();

    try {
      await this.client.connect();
    } catch {
      // Connect in background if agent is still starting
    }

    await this._syncSettings();
    await this.autocompleter.refreshSuggestions();

    // Render persistent initial banner
    this.refreshBanner(true);

    this._startReadline();
  }

  private async _syncSettings(): Promise<void> {
    if (!this.client.connected) return;
    try {
      const settings = await this.client.getSettings();
      if (typeof settings.voice_enabled === 'boolean') {
        this.voiceEnabled = settings.voice_enabled;
      }
      if (typeof settings.default_model === 'string') {
        this.currentModel = settings.default_model;
      }
      if (typeof settings.preferred_provider === 'string' && settings.preferred_provider) {
        this.currentProvider = settings.preferred_provider;
      }
      if (settings.tool_routing_mode === 'v1' || settings.tool_routing_mode === 'v2') {
        this.toolRoutingMode = settings.tool_routing_mode;
      }
      if (typeof settings.tool_routing_shadow_enabled === 'boolean') {
        this.toolRoutingShadowEnabled = settings.tool_routing_shadow_enabled;
      }
      await this._refreshProviderUsage();
      this.fixedInput?.render();
    } catch {
      // Fallback defaults
    }
  }

  public refreshBanner(clearScreen: boolean = false): void {
    const status: BannerStatusOptions = {
      connected: this.client.connected,
      wsUrl: this.client.url,
      voiceEnabled: this.voiceEnabled,
      isCapturingVoice: this.isCapturingVoice,
      currentModel: this.currentModel,
      activeTasksCount: this.activeTasksCount,
    };
    const wasActive = Boolean(this.fixedInput);
    if (wasActive) this.fixedInput?.pause();
    renderHeader(status, clearScreen);
    if (wasActive) this.fixedInput?.resume();
  }

  private _setupClientEvents(): void {
    this.client.on('connected', async () => {
      this.startupFailed = false;
      await this._syncSettings();
      await this.autocompleter.refreshSuggestions();
      this._promptUser();
    });

    this.client.on('disconnected', () => {
      this._promptUser();
    });

    this.client.on('auto_spawning_agent', () => {
      if (!this.asciiCallPanelOpen) this.fixedInput?.render();
    });

    this.client.on('agent_start_failed', (data: { error?: string }) => {
      this.startupFailed = true;
      this._writeOut(
        `\n  ${chalk.red('✖')} ${chalk.redBright(getUserFacingError(
          data?.error,
          'No se pudo iniciar el agente local. Abre HELIX Desktop y vuelve a intentarlo.',
        ))}\n`,
      );
      this._promptUser();
    });

    // Voice Capture indicator
    this.client.on('voice_capture_started', () => {
      this.isCapturingVoice = true;
      if (!this.asciiCallPanelOpen) {
        process.stdout.write(`\n${chalk.bgRed.white.bold(' 🎙️   [VOZ DETECTADA - HEY HELIX]: Capturando audio... ')}\n`);
      }
    });

    this.client.on('voice_capture_stopped', () => {
      this.isCapturingVoice = false;
      if (!this.asciiCallPanelOpen) {
        process.stdout.write(`\n${chalk.bgCyan.black.bold(' 🔊 [AUDIO RECIBIDO]: Procesando voz... ')}\n`);
      }
      this._promptUser();
    });

    // Live Voice session events
    this.client.on('VOICE_STATE', (payload: { state?: string }) => {
      if (!this.asciiCallPanelOpen && payload?.state) {
        process.stdout.write(`\r  ${chalk.hex('#FF9F1C')('◉')} ${chalk.gray(`[Helix Live Voice: ${payload.state}]`)} `);
      }
    });

    this.client.on('VOICE_TRANSCRIPT', (payload: { text?: string; final?: boolean }) => {
      if (!this.asciiCallPanelOpen && payload?.text && payload.final) {
        process.stdout.write(`\r\x1b[K  ${chalk.hex('#FFB300')('🗣️  Tú:')} "${payload.text}"\n`);
      }
    });

    this.client.on('VOICE_ASSISTANT_TEXT', (payload: { speech_text?: string; had_code?: boolean }) => {
      if (!this.asciiCallPanelOpen && payload?.speech_text) {
        process.stdout.write(`\r\x1b[K  ${chalk.hex('#FF8C00').bold('⬡ Helix:')} ${payload.speech_text}\n`);
      }
    });

    this.client.on('VOICE_CONFIRMATION_REQUEST', (payload: { request_id?: string; speech_text?: string; action?: string }) => {
      this.activeVoiceConfirmationId = payload?.request_id || null;
      if (!this.asciiCallPanelOpen) {
        process.stdout.write(`\r\x1b[K\n  ${chalk.yellowBright.bold('⚠️  CONFIRMACIÓN REQUERIDA:')} ${payload?.speech_text || payload?.action}\n  ${chalk.gray('(Responde "sí", "dale" o "cancela" aquí, o habla por voz. Nunca se aprueba por silencio)')}\n`);
      }
    });

    this.client.on('VOICE_CONFIRMATION_RESOLVED', () => {
      this.activeVoiceConfirmationId = null;
    });

    this.client.on('VOICE_SESSION_CLOSED', () => {
      this.activeVoiceSessionId = null;
      this.activeVoiceConfirmationId = null;
    });

    this.client.on('VOICE_ERROR', (payload: { message?: string; code?: string }) => {
      if (!this.asciiCallPanelOpen) {
        process.stdout.write(`\r\x1b[K  ${chalk.red('✖')} ${payload?.message || 'Error en la sesión de voz.'}\n`);
        if (payload?.code === 'SERVER_AUDIO_FAILED') {
          process.stdout.write(chalk.gray('  La captura del host requiere el paquete opcional sounddevice.\n'));
        }
      }
    });

    // ReAct Step Progress & Thoughts
    this.client.on('react_step', (step: { iteration?: number; role?: string }) => {
      const iter = step?.iteration ?? 1;
      const role = step?.role ? chalk.gray(` (${step.role})`) : '';
      this._writeOut(`  ${chalk.hex('#FF9F1C')('◆')} ${chalk.gray(`Paso ${iter}${role} — Razonando...`)}\n`);
    });

    this.client.on('react_micro_step', (step: { label?: string; step?: string }) => {
      if (!this.thoughtsEnabled) return;
      const label = step?.label || step?.step;
      if (label) {
        this._writeOut(`  ${chalk.gray('💭')} ${chalk.dim(label)}\n`);
      }
    });

    this.client.on('agent_thought', (payload: { thought?: string; content?: string }) => {
      if (!this.thoughtsEnabled) return;
      const thought = (payload?.thought || payload?.content || '').trim();
      if (thought) {
        this._writeOut(`  ${chalk.gray('💭')} ${chalk.dim.italic(thought)}\n`);
      }
    });

    this.client.on('tool_executed', (payload: Record<string, unknown>) => {
      const toolName = typeof payload?.tool === 'string' ? payload.tool : '';
      const diff = extractDiffFromToolPayload(payload || {});
      if (diff) {
        this.lastDiff = diff;
        this._writeOut(`\n  ${chalk.hex('#EE6018').bold(`Diff (${toolName || 'edit'})`)}\n${formatCodeDiff(diff, this.plain)}\n\n`);
      }
    });

    this.client.on('agent_update', (payload: { event_type?: string; name?: string; role?: string; agent_id?: string }) => {
      const ev = payload?.event_type || '';
      const label = payload?.name || payload?.role || payload?.agent_id || 'subagente';
      if (ev === 'SUBAGENT_SPAWNED' || ev === 'AGENT_STARTED') {
        this._writeOut(`  ${chalk.hex('#EE6018')('◈')} ${chalk.gray(`Orquestación: ${label} iniciado`)}\n`);
      } else if (ev === 'AGENT_COMPLETED') {
        this._writeOut(`  ${chalk.green('◈')} ${chalk.gray(`Orquestación: ${label} completado`)}\n`);
      } else if (ev === 'AGENT_FAILED') {
        this._writeOut(`  ${chalk.red('◈')} ${chalk.gray(`Orquestación: ${label} falló`)}\n`);
      }
    });

    this.client.on('TOOL_ROUTING_SESSION_KPI', (payload: {
      engine?: string;
      unique_tools?: number;
      registered_tools?: number;
      schema_reduction_pct?: number;
      tokens?: { prompt?: number | null; completion?: number | null; total?: number | null };
    }) => {
      if (payload?.tokens) {
        if (typeof payload.tokens.total === 'number') this.totalTokens += payload.tokens.total;
        if (!this.asciiCallPanelOpen) this.fixedInput?.render();
      }
      if (!this.thoughtsEnabled) return;
      if (typeof payload?.unique_tools === 'number' && typeof payload?.registered_tools === 'number') {
        this._writeOut(
          `  ${chalk.gray('⚡')} ${chalk.dim(`Routing ${payload.engine || 'v2'}: ${payload.unique_tools}/${payload.registered_tools} tools (-${payload.schema_reduction_pct ?? 0}%)`)}\n`,
        );
      }
    });

    this.client.on('question_asked', async (payload: { question_id?: string; question?: string; options?: string[] }) => {
      await this._handleQuestionCard(payload);
    });

    // Agent assistant message (handles both progressive/streaming chunks and final response)
    this.client.on('agent_message', (payload: {
      task_id?: string;
      role?: string;
      content?: string;
      model?: string;
      provider?: string;
      streaming?: boolean;
      partial?: boolean;
      is_partial?: boolean;
      delta?: string;
      usage?: { prompt_tokens?: number; completion_tokens?: number; total_tokens?: number };
    }) => {
      const isPartial = Boolean(payload?.streaming || payload?.partial || payload?.is_partial);
      const rawContent = payload?.content ?? '';
      if (isPartial) {
        this.streamingTaskId = payload?.task_id || this.activeTaskId;
        this.streamingBuffer = typeof payload?.delta === 'string'
          ? this.streamingBuffer + payload.delta
          : rawContent;
        return;
      }

      this.streamingTaskId = null;
      this.streamingBuffer = '';
      this.isProcessingPrompt = false;
      this.goalActive = false;
      this.goalPaused = false;
      this.activeTaskId = null;
      if (this.activeTasksCount > 0) this.activeTasksCount--;
      if (payload?.provider) this.currentProvider = payload.provider;
      if (payload?.model) this.currentModel = payload.model;
      if (payload?.usage) {
        this.totalTokens += payload.usage.total_tokens || 0;
      }

      const content = rawContent;
      const modelBadge = payload?.model
        ? chalk.gray(` [${payload.model}]`)
        : '';

      const formatted = formatTerminalMarkdown(content, this.plain);
      const contentLines = formatted.trim().split('\n');
      const block = [
        '',
        `  ${chalk.hex('#FF8C00').bold('⬡ HELIX')}${modelBadge}`,
        ...contentLines.map((line) => `  ${chalk.gray('│')} ${line}`),
        '',
      ].join('\n');
      this._writeOut(`${block}\n`);

      this.conversationHistory.push({ role: 'assistant', content });
      this._saveSessionSnapshot();
      this._autoCompactIfNeeded();
      this._promptUser();
    });

    // Confirmation request from agent
    this.client.on('confirmation_request', async (req: ConfirmationRequest) => {
      await this._handleConfirmationDialog(req);
    });

    // Task updates
    this.client.on('task_update', (task: { task_id?: string; status?: string; prompt?: string }) => {
      if (task.status === 'RUNNING') {
        this.activeTaskId = task.task_id || null;
      }
    });

    this.client.on('browser_frame', (payload: {
      conversation_id?: string;
      mime_type?: string;
      image_base64?: string;
    }) => {
      if (
        this.asciiCallPanelOpen
        ||
        !this.browserLiveViewEnabled
        || !payload?.conversation_id?.startsWith('cli_')
        || payload.mime_type !== 'image/jpeg'
        || typeof payload.image_base64 !== 'string'
      ) {
        return;
      }
      try {
        process.stdout.write('\r\x1b[K');
        console.log(`\n${CYAN_BOLD('  HELIX LIVE BROWSER')}`);
        console.log(renderJpegAsAscii(payload.image_base64));
        this._promptUser();
      } catch (error) {
        console.log(RED(`  ${getUserFacingError(
          error,
          'No se pudo mostrar la vista del navegador. Cierra y vuelve a abrir la sesión.',
        )}`));
      }
    });
  }

  private async _handleConfirmationDialog(req: ConfirmationRequest): Promise<void> {
    console.log(`\n${YELLOW_BOLD('⚠️   CONFIRMACIÓN DE ACCIÓN REQUERIDA')}`);
    console.log(`  Acción:      ${chalk.white.bold(req.action || req.tool || 'Acción del sistema')}`);
    if (req.description) {
      console.log(`  Descripción: ${DIM(req.description)}`);
    }
    if (req.arguments && Object.keys(req.arguments).length > 0) {
      console.log(`  Parámetros:  ${GRAY(JSON.stringify(req.arguments))}`);
    }

    this._pauseInput();
    try {
      const answer = await prompts({
        type: 'confirm',
        name: 'confirmed',
        message: '¿Permitir al agente ejecutar esta acción?',
        initial: true,
      });

      const reqId = req.request_id || req.id || '';
      if (answer && answer.confirmed) {
        this.client.confirmAction(reqId);
        this._writeOut(GREEN('  ✔ Acción confirmada.\n\n'));
      } else {
        this.client.rejectAction(reqId);
        this._writeOut(RED('  ✖ Acción rechazada.\n\n'));
      }
    } finally {
      this._resumeInput();
    }
  }

  private _writeOut(text: string): void {
    if (this.asciiCallPanelOpen) return;
    if (this.fixedInput) {
      this.fixedInput.writeAbove(text);
    } else {
      process.stdout.write(text);
    }
  }

  private _pauseInput(): void {
    this.fixedInput?.pause();
    this.rl?.pause();
  }

  private _resumeInput(): void {
    if (this.fixedInput) {
      this.fixedInput.resume();
    } else {
      if (process.stdin.isTTY && typeof process.stdin.setRawMode === 'function') {
        try {
          process.stdin.setRawMode(false);
        } catch {}
      }
      this.rl?.resume();
      this._promptUser();
    }
  }

  private _startReadline(): void {
    if (process.stdin.setEncoding) {
      process.stdin.setEncoding('utf-8');
    }
    const isInteractive = Boolean(process.stdin.isTTY && process.stdout.isTTY && !this.plain);
    if (isInteractive) {
      this.fixedInput = new FixedBottomInput({
        onSubmit: async (line: string) => {
          await this._handleInputLine(line.trim());
        },
        onInterrupt: () => {
          if (this.isProcessingPrompt && this.activeTaskId) {
            this._writeOut(YELLOW('\n[!] Cancelando tarea activa...\n'));
            this.client.cancelTask(this.activeTaskId);
            this.isProcessingPrompt = false;
            this.activeTaskId = null;
          } else {
            this.fixedInput?.stop();
            console.log(DIM('\n¡Hasta pronto!'));
            this.client.close();
            process.exit(0);
          }
        },
        onCommands: () => this._openCommandsPalette(),
        onComplete: (line: string) => this.autocompleter.completer(line),
        onGoalKey: (action: 'pause_toggle' | 'stop') => {
          if (!this.isProcessingPrompt && !this.goalActive) return false;
          if (action === 'stop') {
            if (this.activeTaskId) this.client.cancelTask(this.activeTaskId);
            else this.client.emergencyStop();
            this.isProcessingPrompt = false;
            this.goalActive = false;
            this.goalPaused = false;
            this._writeOut(RED('\n  ⏹ Tarea *goal detenida (Esc).\n'));
            return true;
          }
          if (action === 'pause_toggle' && this.goalActive && this.activeTaskId) {
            this.goalPaused = !this.goalPaused;
            if (this.goalPaused) {
              this.client.pauseTask(this.activeTaskId);
              this._writeOut(YELLOW('\n  ⏸ *goal pausado (presiona k para continuar).\n'));
            } else {
              this.client.resumeTask(this.activeTaskId);
              this._writeOut(GREEN('\n  ▶ *goal reanudado.\n'));
            }
            return true;
          }
          return false;
        },
        isDisabled: () => !this.client.connected && !this.startupFailed,
        getPlaceholder: () => {
          if (this.client.connected) return 'Pide algo a HELIX o escribe /commands';
          if (this.startupFailed) return 'HELIX device unavailable';
          return 'Waiting for Helix device...';
        },
        getModelLabel: () => {
          if (!this.sidebarOpen) return this.currentModel || 'HELIX Auto';
          return [
            `${this.currentProvider}/${this.currentModel || 'auto'}`,
            `${this.totalTokens.toLocaleString()} tokens`,
            this.toolRoutingMode.toUpperCase(),
            `compact:${this.compactedCount}`,
          ].join(' · ');
        },
        getAttachments: () => this.pendingAttachments,
      });
      this.fixedInput.start();
      return;
    }

    const rl = readline.createInterface({
      input: process.stdin,
      output: process.stdout,
      completer: (line: string) => this.autocompleter.completer(line),
      terminal: Boolean(process.stdin.isTTY && process.stdout.isTTY),
    });

    this.rl = rl;

    rl.on('line', async (line: string) => {
      await this._handleInputLine(line.trim());
    });

    rl.on('close', () => {
      console.log(DIM('\nCerrando sesión de HELIX CLI...'));
      this.client.close();
      process.exit(0);
    });

    // Ctrl+C handling: Cancel active task if running, or exit
    rl.on('SIGINT', () => {
      if (this.isProcessingPrompt && this.activeTaskId) {
        console.log(YELLOW('\n[!] Cancelando tarea activa...'));
        this.client.cancelTask(this.activeTaskId);
        this.isProcessingPrompt = false;
        this.activeTaskId = null;
        this._promptUser();
      } else {
        console.log(DIM('\n¡Hasta pronto!'));
        this.client.close();
        process.exit(0);
      }
    });

    this._promptUser();
  }

  private _promptUser(): void {
    if (this.asciiCallPanelOpen) return;
    if (this.fixedInput) {
      this.fixedInput.render();
      return;
    }
    if (!this.rl) return;
    const promptPrefix = `  ${chalk.hex('#FF8C00').bold('helix')} ${chalk.gray('❯')} `;
    this.rl.setPrompt(promptPrefix);
    this.rl.prompt();
  }

  private async _handleInputLine(line: string): Promise<void> {
    if (!line) {
      this._promptUser();
      return;
    }

    if (this.client.isStarting) {
      this._writeOut(`\n  ${chalk.yellow('⚠️')}  ${chalk.yellowBright('El servicio de HELIX se está iniciando en segundo plano. Espera a que termine antes de enviar comandos o reintentar.')}\n`);
      this._promptUser();
      return;
    }

    if (line.toLowerCase().startsWith('*compacting')) {
      this._compactHistory(true);
      this._promptUser();
      return;
    }

    if (line.toLowerCase().startsWith('*goal')) {
      const goalObj = line.slice(5).trim();
      await this._startGoalMode(goalObj);
      return;
    }

    if (this.client.isStarting) {
      this._writeOut(`\n  ${chalk.yellow('⚠️')}  ${chalk.yellowBright('El servicio de HELIX se está iniciando en segundo plano. Espera a que termine antes de enviar comandos o reintentar.')}\n`);
      this._promptUser();
      return;
    }

    // --- Slash commands handling ---
    if (line.startsWith('/')) {
      const parts = line.split(/\s+/);
      const cmd = parts[0].toLowerCase();
      const args = line.slice(cmd.length).trim();

      switch (cmd) {
        case '/':
        case '/commands':
          await this._openCommandsPalette();
          break;

        case '/session':
        case '/sessions':
          await this._openSessionsPalette();
          break;

        case '/new':
          this._startNewSession();
          break;

        case '/sidebar':
          this.sidebarOpen = !this.sidebarOpen;
          this._writeOut(
            this.sidebarOpen
              ? GREEN('  ◫ Detalles de contexto visibles en la barra inferior.\n')
              : YELLOW('  ◫ Detalles de contexto ocultos.\n'),
          );
          break;

        case '/call':
          await this._openCallPanel();
          break;

        case '/call-orquest':
          await this._openOrchestrationCallPanel();
          break;

        case '/goal':
          await this._startGoalMode(args);
          return;

        case '/compact':
          this._compactHistory(true);
          break;

        case '/export':
          this._exportConversation(args);
          break;

        case '/diff':
          if (this.lastDiff) {
            this._writeOut(`\n${formatCodeDiff(this.lastDiff, this.plain)}\n\n`);
          } else {
            this._writeOut(GRAY('  No hay diffs de código registrados en esta sesión.\n'));
          }
          break;

        case '/copy':
          this._copyLastResponse();
          break;

        case '/history':
          this._showHistorySummary();
          break;

        case '/image':
          this._stageAttachment(args, true);
          break;

        case '/attach':
        case '/file':
          this._stageAttachment(args, false);
          break;

        case '/clear-attachments':
          this.pendingAttachments = [];
          this._writeOut(YELLOW('  Adjuntos pendientes eliminados.\n'));
          break;

        case '/thoughts': {
          const mode = args.trim().toLowerCase();
          if (mode === 'on') this.thoughtsEnabled = true;
          else if (mode === 'off') this.thoughtsEnabled = false;
          else this.thoughtsEnabled = !this.thoughtsEnabled;
          this._writeOut(
            this.thoughtsEnabled
              ? GREEN('  💭 Pensamientos del agente activados.\n')
              : YELLOW('  💭 Pensamientos del agente ocultos.\n'),
          );
          break;
        }

        case '/routing': {
          const mode = args.trim().toLowerCase();
          if (mode === 'v1' || mode === 'v2') {
            try {
              await this.client.saveSettings({ tool_routing_mode: mode });
              this.toolRoutingMode = mode;
              this._writeOut(GREEN(`  ⚡ Motor de herramientas cambiado a ${mode.toUpperCase()}.\n`));
            } catch (error) {
              this._writeOut(RED(`  ✖ ${getUserFacingError(error, 'No se pudo guardar el motor de herramientas.')}\n`));
            }
          } else if (mode === 'shadow') {
            const nextEnabled = !this.toolRoutingShadowEnabled;
            try {
              await this.client.saveSettings({ tool_routing_shadow_enabled: nextEnabled });
              this.toolRoutingShadowEnabled = nextEnabled;
              this._writeOut(GREEN(`  ⚡ Modo sombra V1/V2: ${nextEnabled ? 'on' : 'off'}.\n`));
            } catch (error) {
              this._writeOut(RED(`  ✖ ${getUserFacingError(error, 'No se pudo guardar el modo sombra.')}\n`));
            }
          } else {
            this._writeOut(CYAN(`  ⚡ Motor actual: ${this.toolRoutingMode.toUpperCase()} (shadow: ${this.toolRoutingShadowEnabled ? 'on' : 'off'})\n`));
          }
          break;
        }

        case '/help':
          this.autocompleter.renderHelp();
          break;

        case '/clear':
          this.refreshBanner(true);
          break;

        case '/config-apikey':
          this.rl?.pause();
          try {
            await handleConfigApiKey(this.client);
          } finally {
            if (process.stdin.isTTY && typeof process.stdin.setRawMode === 'function') {
              try { process.stdin.setRawMode(false); } catch {}
            }
            this.rl?.resume();
          }
          break;

        case '/show-apikey':
          await handleShowApiKey(this.client);
          break;

        case '/skill':
          await handleListSkills(this.client, args || undefined);
          break;

        case '/create-skill':
          this.rl?.pause();
          try {
            await handleCreateSkill(this.client);
            await this.autocompleter.refreshSuggestions();
          } finally {
            if (process.stdin.isTTY && typeof process.stdin.setRawMode === 'function') {
              try { process.stdin.setRawMode(false); } catch {}
            }
            this.rl?.resume();
          }
          break;

        case '/mcp':
          if (args?.trim().toLowerCase() === 'defaults') handleMcpDefaults();
          else await handleListMcp(this.client);
          break;

        case '/create-mcp':
          this.rl?.pause();
          try {
            await handleCreateMcp(this.client);
            await this.autocompleter.refreshSuggestions();
          } finally {
            if (process.stdin.isTTY && typeof process.stdin.setRawMode === 'function') {
              try { process.stdin.setRawMode(false); } catch {}
            }
            this.rl?.resume();
          }
          break;

        case '/live':
        case '/live-voice': {
          const action = args.trim().toLowerCase();
          if (action === 'stop' || action === 'off' || action === 'end') {
            if (this.activeVoiceSessionId) {
              this.client.send('VOICE_SESSION_STOP', { session_id: this.activeVoiceSessionId });
              this.activeVoiceSessionId = null;
            }
            this.activeVoiceConfirmationId = null;
            console.log(YELLOW('  Helix Live Voice finalizado.\n'));
          } else {
            const sid = `cli_voice_${Date.now()}`;
            this.activeVoiceSessionId = sid;
            this.activeVoiceConfirmationId = null;
            console.log(ORANGE_BOLD('\n  Iniciando Helix Live Voice ($0 local)...'));
            console.log(GRAY('  Captura de audio activa en el host. Habla con naturalidad.'));
            console.log(DIM('  (Usa "/live stop" para finalizar la llamada)\n'));
            this.client.send('VOICE_SESSION_START', {
              session_id: sid,
              mode: 'live',
              server_audio: true,
              language: 'es',
              tts_enabled: true,
              silence_ms: 700,
            });
          }
          break;
        }

        case '/microphone': {
          const newState = await handleMicrophoneCommand(this.client, args, this.voiceEnabled);
          this.voiceEnabled = newState;
          break;
        }

        case '/browser': {
          const browserArgs = args.trim().split(/\s+/);
          if (browserArgs[0]?.toLowerCase() === 'live') {
            const requestedState = browserArgs[1]?.toLowerCase();
            if (requestedState && !['on', 'off'].includes(requestedState)) {
              console.log(YELLOW('  Uso: /browser live [on|off]\n'));
              break;
            }
            this.browserLiveViewEnabled = requestedState
              ? requestedState === 'on'
              : !this.browserLiveViewEnabled;
            console.log(
              this.browserLiveViewEnabled
                ? GREEN('  Vista ASCII del navegador activada.\n')
                : YELLOW('  Vista ASCII del navegador desactivada.\n'),
            );
            break;
          }
          await handleBrowserCommand(this.client, args);
          break;
        }

        case '/computer':
        case '/screen':
        case '/shell':
        case '/files':
        case '/web':
          this._sendToolCommand(cmd, args);
          break;

        case '/subagents':
          await handleSubagentsCommand(this.client, args);
          break;

        case '/tasks':
          await this._handleListTasks();
          break;

        case '/model':
          await handleModelCommand(this.client, args);
          break;

        case '/models':
          await this._handleListModels();
          break;

        case '/memory':
          await handleMemoryCommand(this.client, args);
          break;

        case '/status':
          await this._handleStatus();
          break;

        case '/providers':
          await handleProviders(this.client);
          break;

        case '/capabilities':
          await handleCapabilities(this.client);
          break;

        case '/settings':
          if (process.stdin.isTTY && process.stdout.isTTY && !this.plain) {
            await this._openSettingsPalette();
          } else {
            await handleSettings(this.client);
          }
          break;

        case '/stop':
          this._writeOut(RED_BOLD('\n[PARADA DE EMERGENCIA]: Cancelando todas las tareas activas...\n'));
          this.client.emergencyStop();
          this.isProcessingPrompt = false;
          this.activeTaskId = null;
          this._writeOut(GREEN('✔ Todas las tareas han sido detenidas.\n'));
          break;

        case '/exit':
        case '/quit':
          await this.browserBridge?.close();
          this.client.close();
          process.exit(0);
          break;

        default:
          this._writeOut(YELLOW(`Comando desconocido: "${cmd}". Escribe /help para ver la lista de comandos.\n`));
          break;
      }

      this._promptUser();
      return;
    }

    // --- Typed answers to a pending voice confirmation ---
    if (this.activeVoiceConfirmationId && this.activeVoiceSessionId) {
      process.stdout.write(`  ${chalk.gray('→')} ${highlightMentions(line, this.autocompleter.getSkills())}\n`);
      const sent = this.client.send('VOICE_CONFIRMATION_TEXT', {
        session_id: this.activeVoiceSessionId,
        request_id: this.activeVoiceConfirmationId,
        text: line,
      });
      if (!sent) {
        console.log(RED('✖ No se pudo enviar la confirmación (WebSocket desconectado).'));
      }
      this._promptUser();
      return;
    }

    this._sendUserPrompt(line);
  }

  private _sendToolCommand(command: string, args: string): void {
    const instructions: Record<string, string> = {
      '/computer': 'Usa las herramientas autorizadas de control del escritorio de HELIX para completar esta solicitud y conserva el flujo normal de permisos y confirmaciones:',
      '/screen': 'Inspecciona la pantalla actual con las capacidades de visión de HELIX solo si están habilitadas; conserva las políticas de permisos y privacidad:',
      '/shell': 'Usa las herramientas de terminal de HELIX para esta solicitud, respetando la política de confirmación y sandbox configurada:',
      '/files': 'Usa las herramientas de archivos de HELIX para esta solicitud y respeta las rutas protegidas y las confirmaciones requeridas:',
      '/web': 'Investiga esta consulta con las herramientas web de HELIX y distingue los datos encontrados de las inferencias:',
    };
    const instruction = instructions[command];
    if (!instruction) return;
    if (!args.trim()) {
      this._writeOut(YELLOW(`  Uso: ${command} <solicitud>\n`));
      return;
    }
    this._sendUserPrompt(`${instruction} ${args}`, `${command} ${args}`);
  }

  private _sendUserPrompt(line: string, echoText: string = line): void {
    // --- Direct chat message / @skill / #mcp ---
    if (!this.client.connected) {
      console.log(YELLOW('⚠ El agente no está conectado actualmente. Intentando enviar de todos modos...'));
    }

    // Highlight skills in strong orange (#FF8C00) and mcps in cyan
    const knownSkills = this.autocompleter.getSkills();
    const displayLine = summarizeLongPrompt(echoText);
    const formattedEcho = highlightMentions(displayLine, knownSkills);
    const attachmentsToSend = this.pendingAttachments.map(({ name, mime_type, size, data_base64 }) => ({
      name,
      mime_type,
      size,
      data_base64,
    }));
    const attachSummary = attachmentsToSend.length > 0
      ? chalk.hex('#F4A261')(` [${attachmentsToSend.length} adjunto${attachmentsToSend.length > 1 ? 's' : ''}]`)
      : '';
    this.pendingAttachments = [];

    // Record user message in history
    this.conversationHistory.push({ role: 'user', content: line });
    this.isProcessingPrompt = true;
    this.activeTasksCount++;

    this._writeOut(`  ${chalk.gray('→')} ${formattedEcho}${attachSummary}\n`);
    this._writeOut(`  ${chalk.hex('#FF9F1C')('◆')} ${chalk.gray('Procesando...')}\n`);

    const sent = this.client.sendUserText(
      line,
      this.conversationId,
      this.conversationHistory.slice(-10),
      attachmentsToSend.length > 0 ? attachmentsToSend : undefined,
    );

    if (!sent) {
      this._writeOut(RED('✖ Error: No se pudo enviar el mensaje (WebSocket desconectado).\n'));
      this.isProcessingPrompt = false;
      this.activeTasksCount = Math.max(0, this.activeTasksCount - 1);
      this._promptUser();
    }
  }

  private async _handleListTasks(): Promise<void> {
    try {
      const tasks = await this.client.getTasks();
      console.log(`\n${BOLD('📋 Tareas Registradas en HELIX:')}\n`);
      if (!tasks || tasks.length === 0) {
        console.log(GRAY('  No hay tareas recientes registradas.\n'));
        return;
      }

      for (const t of tasks.slice(-10)) {
        let statusBadge = chalk.gray(t.status);
        if (t.status === 'COMPLETED') statusBadge = chalk.green('✔ Completada');
        if (t.status === 'RUNNING') statusBadge = chalk.yellow('⏳ En ejecución');
        if (t.status === 'FAILED') statusBadge = chalk.red('✖ Fallida');
        if (t.status === 'CANCELLED') statusBadge = chalk.gray('○ Cancelada');

        console.log(`  ${statusBadge} ${DIM(t.task_id)}`);
        if (t.prompt) console.log(`    ${chalk.white(t.prompt)}`);
        console.log('');
      }
    } catch (err) {
      console.log(RED(`  ${getUserFacingError(err, 'No se pudieron cargar las tareas. Comprueba que HELIX esté conectado e inténtalo de nuevo.')}\n`));
    }
  }

  private async _handleListModels(): Promise<void> {
    try {
      const models = await this.client.getModels();
      console.log(`\n${BOLD('🧠 Modelos Disponibles en Proveedores Configurados:')}\n`);
      if (!models || models.length === 0) {
        console.log(GRAY('  No hay modelos disponibles. Configura tus API Keys con /config-apikey.\n'));
        return;
      }

      for (const m of models) {
        console.log(`  ${CYAN('•')} ${chalk.bold(m.id)} ${DIM(`[${m.provider}]`)}`);
      }
      console.log('');
    } catch (err) {
      console.log(RED(`  ${getUserFacingError(err, 'No se pudieron cargar los modelos. Comprueba la conexión e inténtalo de nuevo.')}\n`));
    }
  }

  private async _handleStatus(): Promise<void> {
    console.log('');
    console.log(`  ${chalk.hex('#FF8C00').bold('⬡ Estado del Sistema')}`);
    console.log(`  ${chalk.gray('─'.repeat(40))}`);
    console.log(`  ${chalk.gray('Agente WS')}     ${this.client.connected ? chalk.green('● Conectado') : chalk.red('● Desconectado')} ${chalk.gray(this.client.url)}`);
    console.log(`  ${chalk.gray('Micrófono')}     ${this.voiceEnabled ? chalk.green('● Activo') + chalk.gray(' (hey helix)') : chalk.red('● Inactivo')}`);
    console.log(`  ${chalk.gray('Conversación')}  ${chalk.gray(this.conversationId)} ${chalk.gray(`(${this.conversationHistory.length} msgs)`)}`);
    console.log(`  ${chalk.gray('Skills')}        ${chalk.hex('#FF8C00').bold(this.autocompleter.getSkills().length.toString())} registradas`);
    console.log(`  ${chalk.gray('MCP Tools')}     ${chalk.cyan.bold(this.autocompleter.getMcpTools().length.toString())} disponibles`);
    console.log('');
  }

  private _stageAttachment(rawPath: string, imageOnly: boolean): void {
    const cleanPath = rawPath.trim().replace(/^["']|["']$/g, '');
    if (!cleanPath) {
      this._writeOut(YELLOW(`  Uso: ${imageOnly ? '/image' : '/attach'} <ruta_del_archivo>\n`));
      return;
    }
    const resolved = path.resolve(cleanPath);
    if (!fs.existsSync(resolved) || !fs.statSync(resolved).isFile()) {
      this._writeOut(RED(`  ✖ Archivo no encontrado: ${resolved}\n`));
      return;
    }
    const ext = path.extname(resolved).toLowerCase();
    const mimeMap: Record<string, string> = {
      '.png': 'image/png',
      '.jpg': 'image/jpeg',
      '.jpeg': 'image/jpeg',
      '.webp': 'image/webp',
      '.gif': 'image/gif',
      '.txt': 'text/plain',
      '.md': 'text/markdown',
      '.json': 'application/json',
      '.csv': 'text/csv',
      '.pdf': 'application/pdf',
      '.py': 'text/x-python',
      '.ts': 'text/typescript',
      '.js': 'text/javascript',
    };
    const isImage = ['.png', '.jpg', '.jpeg', '.webp', '.gif'].includes(ext);
    if (imageOnly && !isImage) {
      this._writeOut(YELLOW('  ⚠ El archivo no es una imagen soportada (.png, .jpg, .jpeg, .webp, .gif).\n'));
      return;
    }
    const buf = fs.readFileSync(resolved);
    if (buf.length > 10 * 1024 * 1024) {
      this._writeOut(RED('  ✖ El archivo supera el límite de 10 MB.\n'));
      return;
    }
    const name = path.basename(resolved);
    this.pendingAttachments.push({
      name,
      mime_type: mimeMap[ext] || 'application/octet-stream',
      size: buf.length,
      data_base64: buf.toString('base64'),
      isImage,
    });
    this._writeOut(GREEN(`  ✔ Adjunto listo para el próximo mensaje: ${isImage ? '📷' : '📎'} ${name}\n`));
    this.fixedInput?.render();
  }

  private async _openCommandsPalette(): Promise<void> {
    const items: PaletteItem[] = [
      { id: '/status', section: 'Session', label: '/status', description: 'Estado del sistema' },
      { id: '/session', section: 'Session', label: '/session', description: 'Cambiar o abrir sesión' },
      { id: '/new', section: 'Session', label: '/new', description: 'Nueva conversación' },
      { id: '/history', section: 'Session', label: '/history', description: 'Resumen del historial' },
      { id: '/compact', section: 'Session', label: '/compact', description: 'Compactar historial' },
      { id: '/export ', section: 'Session', label: '/export [ruta]', description: 'Exportar a Markdown', insertOnly: true },
      { id: '/copy', section: 'Session', label: '/copy', description: 'Copiar última respuesta' },
      { id: '/tasks', section: 'Session', label: '/tasks', description: 'Ver tareas' },
      { id: '/clear', section: 'Session', label: '/clear', description: 'Limpiar pantalla' },
      { id: '/stop', section: 'Session', label: '/stop', description: 'Parada de emergencia' },
      { id: '/exit', section: 'Session', label: '/exit', description: 'Salir del CLI' },
      { id: '/goal ', section: 'AI & Tools', label: '/goal <objetivo>', description: 'Modo autónomo *goal', insertOnly: true },
      { id: '/sidebar', section: 'AI & Tools', label: '/sidebar', rightText: this.sidebarOpen ? 'on' : 'off', description: 'Detalles compactos de contexto' },
      { id: '/diff', section: 'AI & Tools', label: '/diff', description: 'Ver último diff' },
      { id: '/model', section: 'AI & Tools', label: '/model', description: 'Ver o cambiar modelo', insertOnly: true },
      { id: '/models', section: 'AI & Tools', label: '/models', description: 'Listar modelos' },
      { id: '/routing', section: 'AI & Tools', label: '/routing', rightText: this.toolRoutingMode, description: 'Motor V1/V2' },
      { id: '/thoughts', section: 'AI & Tools', label: '/thoughts', rightText: this.thoughtsEnabled ? 'show' : 'hide' },
      { id: '/providers', section: 'AI & Tools', label: '/providers', description: 'Proveedores y claves' },
      { id: '/capabilities', section: 'AI & Tools', label: '/capabilities', description: 'Capacidades activas' },
      { id: '/memory', section: 'AI & Tools', label: '/memory', description: 'Memoria adaptativa' },
      { id: '/skill', section: 'AI & Tools', label: '/skill', description: 'Listar skills' },
      { id: '/mcp', section: 'AI & Tools', label: '/mcp', description: 'Servidores MCP' },
      { id: '/computer ', section: 'Agent tools', label: '/computer <tarea>', description: 'Control autorizado del escritorio', insertOnly: true },
      { id: '/screen ', section: 'Agent tools', label: '/screen <tarea>', description: 'Inspección de pantalla habilitada', insertOnly: true },
      { id: '/shell ', section: 'Agent tools', label: '/shell <tarea>', description: 'Terminal con permisos y sandbox', insertOnly: true },
      { id: '/files ', section: 'Agent tools', label: '/files <tarea>', description: 'Operaciones de archivos protegidas', insertOnly: true },
      { id: '/web ', section: 'Agent tools', label: '/web <consulta>', description: 'Búsqueda e investigación web', insertOnly: true },
      { id: '/call', section: 'Media & Files', label: '/call', description: 'Panel ASCII Live Audio' },
      { id: '/call-orquest', section: 'Media & Files', label: '/call-orquest', description: 'Panel ASCII Orquestación' },
      { id: '/image ', section: 'Media & Files', label: '/image <ruta>', description: 'Adjuntar imagen', insertOnly: true },
      { id: '/attach ', section: 'Media & Files', label: '/attach <ruta>', description: 'Adjuntar archivo', insertOnly: true },
      { id: '/clear-attachments', section: 'Media & Files', label: '/clear-attachments', description: 'Limpiar adjuntos' },
      { id: '/browser live', section: 'Media & Files', label: '/browser live', rightText: this.browserLiveViewEnabled ? 'on' : 'off' },
      { id: '/live', section: 'Media & Files', label: '/live', description: 'Helix Live Voice' },
      { id: '/microphone', section: 'Media & Files', label: '/microphone', rightText: this.voiceEnabled ? 'on' : 'off' },
      { id: '/subagents', section: 'Media & Files', label: '/subagents', description: 'Panel de subagentes' },
      { id: '/settings', section: 'Configuration', label: '/settings', description: 'Ajustes interactivos' },
      { id: '/config-apikey', section: 'Configuration', label: '/config-apikey', description: 'Configurar API Key' },
      { id: '/show-apikey', section: 'Configuration', label: '/show-apikey', description: 'Ver API Keys' },
      { id: '/create-skill', section: 'Configuration', label: '/create-skill', description: 'Nueva skill' },
      { id: '/create-mcp', section: 'Configuration', label: '/create-mcp', description: 'Nuevo MCP' },
    ];

    this._pauseInput();
    let chosen: PaletteItem | null = null;
    try {
      chosen = await openInteractivePalette({
        title: 'Commands',
        items,
      });
    } finally {
      this._resumeInput();
    }
    if (!chosen) return;
    if (chosen.insertOnly && this.fixedInput) {
      this.fixedInput.setText(chosen.id);
      return;
    }
    await this._handleInputLine(chosen.id);
  }

  private async _openSettingsPalette(): Promise<void> {
    let settingsError: string | null = null;
    this._pauseInput();
    try {
      const settings = await this.client.getSettings();
      const items: PaletteItem[] = [
        { id: 'routing', section: 'Engine', label: 'Tool routing', rightText: this.toolRoutingMode },
        { id: 'shadow', section: 'Engine', label: 'Shadow V1/V2', rightText: this.toolRoutingShadowEnabled ? 'on' : 'off' },
        { id: 'thoughts', section: 'Session', label: 'Progress details', rightText: this.thoughtsEnabled ? 'show' : 'hide' },
        { id: 'browser_live', section: 'Session', label: 'Browser ASCII', rightText: this.browserLiveViewEnabled ? 'on' : 'off' },
        ...buildBooleanSettingsItems(settings),
      ];
      await openInteractivePalette({
        title: 'Settings',
        items,
        footerHint: '←/→ change  ↑/↓ navigate  esc close',
        onLeftRight: async (item) => {
          if (item.id === 'routing') {
            const nextMode = this.toolRoutingMode === 'v2' ? 'v1' : 'v2';
            try {
              await this.client.saveSettings({ tool_routing_mode: nextMode });
              this.toolRoutingMode = nextMode;
              return nextMode;
            } catch (error) {
              settingsError = getUserFacingError(error, 'No se pudo guardar el motor de herramientas.');
              return this.toolRoutingMode;
            }
          }
          if (item.id === 'shadow') {
            const nextEnabled = !this.toolRoutingShadowEnabled;
            try {
              await this.client.saveSettings({ tool_routing_shadow_enabled: nextEnabled });
              this.toolRoutingShadowEnabled = nextEnabled;
              return nextEnabled ? 'on' : 'off';
            } catch (error) {
              settingsError = getUserFacingError(error, 'No se pudo guardar el modo sombra.');
              return this.toolRoutingShadowEnabled ? 'on' : 'off';
            }
          }
          if (item.id === 'thoughts') {
            this.thoughtsEnabled = !this.thoughtsEnabled;
            return this.thoughtsEnabled ? 'show' : 'hide';
          }
          if (item.id === 'browser_live') {
            this.browserLiveViewEnabled = !this.browserLiveViewEnabled;
            return this.browserLiveViewEnabled ? 'on' : 'off';
          }
          if (item.id.startsWith('setting:')) {
            const key = item.id.slice('setting:'.length);
            if (!Object.prototype.hasOwnProperty.call(settings, key) || typeof settings[key] !== 'boolean') {
              return undefined;
            }
            const nextEnabled = !settings[key];
            try {
              await this.client.saveSettings({ [key]: nextEnabled });
              settings[key] = nextEnabled;
              if (key === 'voice_enabled') this.voiceEnabled = nextEnabled;
              return nextEnabled ? 'on' : 'off';
            } catch (error) {
              settingsError = getUserFacingError(error, `No se pudo guardar el ajuste "${key}".`);
              return undefined;
            }
          }
          return undefined;
        },
      });
    } catch (error) {
      settingsError = getUserFacingError(error, 'No se pudieron cargar o guardar los ajustes de HELIX.');
    } finally {
      this._resumeInput();
    }
    if (settingsError) this._writeOut(RED(`  ✖ ${settingsError}\n`));
  }

  private async _handleQuestionCard(payload: { question_id?: string; question?: string; options?: string[] }): Promise<void> {
    const questionId = payload?.question_id || '';
    const question = payload?.question || 'Selecciona una opción';
    const options = Array.isArray(payload?.options) ? payload.options.filter((o) => typeof o === 'string') : [];
    if (!questionId) return;

    if (options.length > 0 && process.stdin.isTTY && process.stdout.isTTY && !this.plain) {
      this._pauseInput();
      let chosen: PaletteItem | null = null;
      try {
        chosen = await openInteractivePalette({
          title: question.slice(0, 60),
          items: [
            ...options.map((opt, idx) => ({
              id: opt,
              section: 'Opciones',
              label: opt,
              rightText: `${idx + 1}`,
            })),
            { id: '__custom__', section: 'Otra respuesta', label: 'Escribir respuesta libre...' },
          ],
        });
      } finally {
        this._resumeInput();
      }
      if (chosen && chosen.id !== '__custom__') {
        this.client.answerQuestion(questionId, chosen.id);
        this._writeOut(GREEN(`  ✔ Respuesta enviada: ${chosen.id}\n`));
        return;
      }
    }

    this._pauseInput();
    try {
      const answer = await prompts({
        type: 'text',
        name: 'value',
        message: question,
      });
      if (answer && typeof answer.value === 'string' && answer.value.trim()) {
        this.client.answerQuestion(questionId, answer.value.trim());
      }
    } finally {
      this._resumeInput();
    }
  }

  private async _refreshProviderUsage(): Promise<void> {
    if (!this.client.connected) return;
    try {
      const providers = await this.client.getProviders();
      const active = providers.find((p) => p.id === this.currentProvider) || providers.find((p) => p.configured);
      if (active) {
        this.currentProvider = active.id;
      }
    } catch {}
  }

  private _sessionsFilePath(): string {
    return path.join(os.homedir(), '.helix', 'cli-sessions.json');
  }

  private _loadSessions(): Array<{ id: string; updatedAt: string; history: Array<{ role: 'user' | 'assistant'; content: string }> }> {
    try {
      const raw = fs.readFileSync(this._sessionsFilePath(), 'utf-8');
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  }

  private _saveSessionSnapshot(): void {
    try {
      const file = this._sessionsFilePath();
      fs.mkdirSync(path.dirname(file), { recursive: true });
      const sessions = this._loadSessions().filter((s) => s.id !== this.conversationId);
      sessions.unshift({
        id: this.conversationId,
        updatedAt: new Date().toISOString(),
        history: this.conversationHistory.slice(-40),
      });
      fs.writeFileSync(file, JSON.stringify(sessions.slice(0, 20), null, 2), 'utf-8');
    } catch {}
  }

  private _startNewSession(): void {
    this.conversationId = `cli_conv_${Date.now()}_${Math.random().toString(36).substring(2, 7)}`;
    this.conversationHistory = [];
    this.totalTokens = 0;
    this.compactedCount = 0;
    this.lastDiff = null;
    this.refreshBanner(true);
    this._writeOut(GREEN(`  ✔ Nueva sesión iniciada: ${this.conversationId}\n`));
  }

  private async _openSessionsPalette(): Promise<void> {
    const saved = this._loadSessions();
    const items: PaletteItem[] = [
      { id: '__new__', section: 'Sessions', label: '+ Nueva sesión', description: 'Crear conversación limpia' },
      ...saved.map((s) => {
        const preview = s.history[0]?.content?.replace(/\s+/g, ' ').slice(0, 32) || 'Sin mensajes';
        return {
          id: s.id,
          section: 'Recientes',
          label: s.id === this.conversationId ? `${s.id} (actual)` : s.id,
          rightText: `${s.history.length} msgs · ${preview}`,
        };
      }),
    ];
    this._pauseInput();
    let chosen: PaletteItem | null = null;
    try {
      chosen = await openInteractivePalette({ title: 'Sessions', items });
    } finally {
      this._resumeInput();
    }
    if (!chosen) return;
    if (chosen.id === '__new__') {
      this._startNewSession();
      return;
    }
    const target = saved.find((s) => s.id === chosen!.id);
    if (target) {
      this.conversationId = target.id;
      this.conversationHistory = [...target.history];
      this.refreshBanner(true);
      this._writeOut(GREEN(`  ✔ Sesión restaurada (${target.history.length} mensajes): ${target.id}\n`));
    }
  }

  private _autoCompactIfNeeded(): void {
    const totalChars = this.conversationHistory.reduce((acc, m) => acc + m.content.length, 0);
    if (this.conversationHistory.length >= 24 || totalChars >= 24000) {
      this._compactHistory(false);
    }
  }

  private _compactHistory(verbose: boolean): void {
    if (this.conversationHistory.length <= 6) {
      if (verbose) this._writeOut(GRAY('  Historial corto; no requiere compactación.\n'));
      return;
    }
    const older = this.conversationHistory.slice(0, -6);
    const recent = this.conversationHistory.slice(-6);
    const digest = older
      .map((m) => `${m.role === 'user' ? 'U' : 'A'}: ${m.content.replace(/\s+/g, ' ').slice(0, 120)}`)
      .join('\n');
    this.conversationHistory = [
      { role: 'assistant', content: `[Resumen compactado de ${older.length} mensajes]\n${digest.slice(0, 2200)}` },
      ...recent,
    ];
    this.compactedCount++;
    this._writeOut(GREEN(`  ⚡ Compacting completado (${older.length} mensajes → resumen + 6 recientes).\n`));
  }

  private async _startGoalMode(goalText: string): Promise<void> {
    if (!goalText) {
      this._writeOut(YELLOW('  Uso: *goal <objetivo> o /goal <objetivo>\n'));
      return;
    }
    this.goalActive = true;
    this.goalPaused = false;
    this.isProcessingPrompt = true;
    this.activeTasksCount++;
    this.conversationHistory.push({ role: 'user', content: `*goal ${goalText}` });
    this._writeOut(`\n  ${chalk.bgHex('#EE6018').black.bold(' *GOAL AUTÓNOMO ')} ${chalk.white(goalText)}\n`);
    this._writeOut(`  ${chalk.gray('Controles: [k] pausar/continuar · [Esc] detener')}\n\n`);
    this.fixedInput?.render();

    const sent = this.client.sendUserText(
      `*goal ${goalText}`,
      this.conversationId,
      this.conversationHistory.slice(-10),
    );
    if (!sent) {
      this.goalActive = false;
      this.isProcessingPrompt = false;
      this.activeTasksCount = Math.max(0, this.activeTasksCount - 1);
      this._writeOut(RED('✖ No se pudo iniciar *goal (WebSocket desconectado).\n'));
    }
  }

  private async _openCallPanel(): Promise<void> {
    const sid = `cli_call_${Date.now()}`;
    this.activeVoiceSessionId = sid;
    const started = this.client.send('VOICE_SESSION_START', {
      session_id: sid,
      mode: 'live',
      server_audio: true,
      language: 'es',
      tts_enabled: true,
      silence_ms: 700,
    });
    if (!started) {
      this.activeVoiceSessionId = null;
      this._writeOut(RED('✖ No se pudo iniciar la llamada: WebSocket desconectado.\n'));
      return;
    }
    this._pauseInput();
    this.asciiCallPanelOpen = true;
    try {
      const opened = await openAsciiCallPanel({
        client: this.client,
        sessionId: sid,
        onClose: () => {
          this.asciiCallPanelOpen = false;
          this.activeVoiceSessionId = null;
        },
      });
      if (!opened) {
        this._writeOut(RED('✖ La llamada requiere una terminal interactiva.\n'));
      }
    } finally {
      this.asciiCallPanelOpen = false;
      this._resumeInput();
    }
  }

  private async _openOrchestrationCallPanel(): Promise<void> {
    let profiles: Array<Record<string, unknown>>;
    try {
      profiles = await this.client.getSubagentProfiles();
    } catch (error) {
      this._writeOut(RED(`✖ No se pudieron cargar los perfiles: ${getUserFacingError(error, 'Comprueba la conexión e inténtalo de nuevo.')}\n`));
      return;
    }
    profiles = profiles.filter((profile) => String(profile.profile_id || profile.name || '').trim());
    if (profiles.length === 0) {
      this._writeOut(YELLOW('No hay perfiles de agentes disponibles para /call-orquest.\n'));
      return;
    }

    const selectedIds = new Set<string>();
    this._pauseInput();
    try {
      while (true) {
        const items: PaletteItem[] = [
          {
            id: '__start__',
            section: 'Iniciar',
            label: `▶ Iniciar llamada de orquestación (${selectedIds.size}/5 seleccionados)`,
            rightText: 'enter',
          },
          ...profiles.map((p) => {
            const pid = String(p.profile_id || p.name || '');
            const name = String(p.name || pid);
            const role = String(p.role || 'subagent');
            return {
              id: pid,
              section: 'Agentes disponibles',
              label: `${selectedIds.has(pid) ? '[✔]' : '[ ]'} ${name}`,
              rightText: role,
            };
          }),
        ];
        const chosen = await openInteractivePalette({
          title: 'Selecciona agentes para /call-orquest',
          items,
          footerHint: 'enter alternar agente / iniciar  esc cancelar',
        });
        if (!chosen) return;
        if (chosen.id === '__start__') break;
        if (selectedIds.has(chosen.id)) selectedIds.delete(chosen.id);
        else if (selectedIds.size < 5) selectedIds.add(chosen.id);
      }

      const selectedProfiles = selectedIds.size > 0
        ? profiles.filter((profile) => selectedIds.has(String(profile.profile_id || profile.name || '')))
        : profiles.slice(0, 2);
      const participants = selectedProfiles.map((profile) =>
        String(profile.profile_id || profile.name || ''),
      ).filter(Boolean);
      const agents: CollaborationAgent[] = selectedProfiles.map((profile) => {
        const id = String(profile.profile_id || profile.name || '');
        return { id, name: String(profile.name || id) };
      });

      const sid = `cli_orq_${Date.now()}`;
      this.activeVoiceSessionId = sid;
      const started = this.client.send('VOICE_SESSION_START', {
        session_id: sid,
        mode: 'live',
        server_audio: true,
        language: 'es',
        tts_enabled: true,
        silence_ms: 700,
      });
      if (!started) {
        this.activeVoiceSessionId = null;
        this._writeOut(RED('✖ No se pudo iniciar la llamada: WebSocket desconectado.\n'));
        return;
      }
      const collaborationStarted = this.client.send('VOICE_COLLABORATION_START', {
        session_id: sid,
        profile_ids: participants,
      });
      if (!collaborationStarted) {
        this.client.send('VOICE_SESSION_STOP', { session_id: sid });
        this.activeVoiceSessionId = null;
        this._writeOut(RED('✖ No se pudo iniciar la colaboración: WebSocket desconectado.\n'));
        return;
      }

      this.asciiCallPanelOpen = true;
      const opened = await openAsciiCallPanel({
        client: this.client,
        sessionId: sid,
        mode: 'orchestration',
        agents,
        onClose: () => {
          this.asciiCallPanelOpen = false;
          this.activeVoiceSessionId = null;
        },
      });
      if (!opened) {
        this._writeOut(RED('✖ La llamada requiere una terminal interactiva.\n'));
      }
    } finally {
      this.asciiCallPanelOpen = false;
      this._resumeInput();
    }
  }

  private _exportConversation(targetPath: string): void {
    const outPath = path.resolve(targetPath.trim() || `helix-chat-${Date.now()}.md`);
    const md = this.conversationHistory
      .map((m) => `### ${m.role === 'user' ? 'Usuario' : 'HELIX'}\n\n${m.content}\n`)
      .join('\n---\n\n');
    fs.writeFileSync(outPath, `# Sesión HELIX (${this.conversationId})\n\n${md}`, 'utf-8');
    this._writeOut(GREEN(`  ✔ Conversación exportada a: ${outPath}\n`));
  }

  private _copyLastResponse(): void {
    const last = [...this.conversationHistory].reverse().find((m) => m.role === 'assistant');
    if (!last) {
      this._writeOut(YELLOW('  No hay respuestas de HELIX para copiar.\n'));
      return;
    }
    try {
      if (process.platform === 'win32') {
        execSync('clip', { input: last.content });
      } else if (process.platform === 'darwin') {
        execSync('pbcopy', { input: last.content });
      } else {
        execSync('xclip -selection clipboard', { input: last.content });
      }
      this._writeOut(GREEN('  ✔ Última respuesta copiada al portapapeles.\n'));
    } catch {
      this._writeOut(YELLOW('  No se pudo acceder al portapapeles del sistema.\n'));
    }
  }

  private _showHistorySummary(): void {
    if (this.conversationHistory.length === 0) {
      this._writeOut(GRAY('  La sesión actual no tiene mensajes aún.\n'));
      return;
    }
    this._writeOut(`\n  ${chalk.hex('#EE6018').bold('Historial de sesión')} (${this.conversationHistory.length} mensajes)\n`);
    for (let i = 0; i < this.conversationHistory.length; i++) {
      const m = this.conversationHistory[i];
      const prefix = m.role === 'user' ? chalk.white('Tú') : chalk.hex('#EE6018')('HELIX');
      const preview = m.content.replace(/\s+/g, ' ').slice(0, 72);
      this._writeOut(`  ${chalk.gray(`${i + 1}.`)} ${prefix}: ${chalk.gray(preview)}\n`);
    }
    this._writeOut('\n');
  }
}
