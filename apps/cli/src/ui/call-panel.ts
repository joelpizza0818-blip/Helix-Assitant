import readline from 'readline';
import type { AgentClient } from '../client/agent-client';
import {
  createCollaborationNuclei,
  normalizeNucleusState,
  renderNucleiFrame,
  type AsciiNucleus,
  type CollaborationAgent,
  type NucleusState,
} from './ascii-nucleus';

export interface CallPanelOptions {
  client: AgentClient;
  sessionId: string;
  mode?: 'live' | 'orchestration';
  agents?: CollaborationAgent[];
  onClose?: () => void;
}

export async function openAsciiCallPanel(options: CallPanelOptions): Promise<boolean> {
  if (!process.stdin.isTTY || !process.stdout.isTTY) {
    options.client.send('VOICE_SESSION_STOP', { session_id: options.sessionId });
    options.onClose?.();
    return false;
  }

  return new Promise((resolve) => {
    let muted = false;
    let closed = false;
    let voiceState: NucleusState = 'IDLE';
    const isOrchestration = options.mode === 'orchestration';
    const nuclei: AsciiNucleus[] = isOrchestration
      ? createCollaborationNuclei(options.agents || [])
      : [{
        id: 'helix',
        aliases: ['helix'],
        type: 'stellar',
        colorScheme: 'default',
        state: 'IDLE',
        audioLevel: 0,
      }];
    const completionTimers = new Map<string, NodeJS.Timeout>();
    let helixSpeechTimer: NodeJS.Timeout | undefined;

    const syncVoiceState = () => {
      if (!isOrchestration) {
        nuclei[0].state = voiceState === 'ERROR' ? 'ERROR' : muted ? 'MUTED' : voiceState;
        return;
      }

      const user = nuclei[0];
      const helix = nuclei[1];
      user.state = voiceState === 'ERROR'
        ? 'ERROR'
        : muted
          ? 'MUTED'
          : voiceState === 'LISTENING'
            ? 'LISTENING'
            : 'IDLE';
      helix.state = ['SPEAKING', 'THINKING', 'PROCESSING', 'AWAITING_CONFIRMATION', 'ERROR']
        .includes(voiceState)
        ? voiceState
        : 'IDLE';
    };

    const onVoiceState = (payload: { state?: string }) => {
      if (payload?.state) {
        voiceState = normalizeNucleusState(payload.state);
        syncVoiceState();
      }
    };
    const onVoiceLevel = (payload: { level?: number }) => {
      const level = typeof payload?.level === 'number' ? Math.max(0, Math.min(1, payload.level)) : 0;
      nuclei[0].audioLevel = level;
    };
    const onAssistant = (payload: { speech_text?: string }) => {
      if (!payload?.speech_text || !isOrchestration) return;
      nuclei[1].state = 'SPEAKING';
      if (helixSpeechTimer) clearTimeout(helixSpeechTimer);
      helixSpeechTimer = setTimeout(() => {
        syncVoiceState();
      }, 1200);
    };
    const onAgentUpdate = (payload: {
      event_type?: string;
      status?: string;
      profile_id?: string;
      agent_id?: string;
      name?: string;
    }) => {
      if (!isOrchestration) return;
      const identifiers = [payload?.profile_id, payload?.agent_id, payload?.name]
        .filter((value): value is string => typeof value === 'string')
        .map((value) => value.toLocaleLowerCase());
      const nucleus = nuclei.slice(2).find((candidate) =>
        candidate.aliases.some((alias) => identifiers.includes(alias.toLocaleLowerCase())),
      );
      if (!nucleus) return;

      const event = `${payload.event_type || ''} ${payload.status || ''}`.toUpperCase();
      const timer = completionTimers.get(nucleus.id);
      if (timer) clearTimeout(timer);
      if (/FAIL|ERROR/.test(event)) {
        nucleus.state = 'ERROR';
      } else if (/COMPLETE|SUCCESS/.test(event)) {
        nucleus.state = 'SPEAKING';
        completionTimers.set(nucleus.id, setTimeout(() => {
          nucleus.state = 'IDLE';
          completionTimers.delete(nucleus.id);
        }, 1200));
      } else if (/SPAWN|START|RUN|WORK|PROGRESS/.test(event)) {
        nucleus.state = 'THINKING';
      }
    };
    const onVoiceError = () => {
      voiceState = 'ERROR';
      syncVoiceState();
    };

    options.client.on('VOICE_STATE', onVoiceState);
    options.client.on('VOICE_LEVEL', onVoiceLevel);
    options.client.on('VOICE_ASSISTANT_TEXT', onAssistant);
    options.client.on('agent_update', onAgentUpdate);
    options.client.on('VOICE_ERROR', onVoiceError);

    const render = () => {
      const columns = process.stdout.columns || 80;
      const rows = process.stdout.rows || 24;
      const time = Date.now() / 1000;
      process.stdout.write(`\u001b[H${renderNucleiFrame(nuclei, columns, rows, time)}`);
    };

    readline.emitKeypressEvents(process.stdin);
    const wasRaw = Boolean((process.stdin as NodeJS.ReadStream).isRaw);
    if (typeof process.stdin.setRawMode === 'function') {
      process.stdin.setRawMode(true);
    }
    process.stdin.resume();
    process.stdout.write('\u001b[?1049h\u001b[?25l\u001b[2J\u001b[H');
    const timer = setInterval(render, 150);

    const cleanup = (stopSession: boolean) => {
      if (closed) return;
      closed = true;
      clearInterval(timer);
      if (helixSpeechTimer) clearTimeout(helixSpeechTimer);
      for (const completionTimer of completionTimers.values()) clearTimeout(completionTimer);
      completionTimers.clear();
      options.client.off('VOICE_STATE', onVoiceState);
      options.client.off('VOICE_LEVEL', onVoiceLevel);
      options.client.off('VOICE_ASSISTANT_TEXT', onAssistant);
      options.client.off('agent_update', onAgentUpdate);
      options.client.off('VOICE_ERROR', onVoiceError);
      options.client.off('VOICE_SESSION_CLOSED', onSessionClosed);
      options.client.off('disconnected', onDisconnected);
      process.stdin.removeListener('keypress', onKey);
      process.stdout.removeListener('resize', onResize);
      process.removeListener('SIGINT', onSignal);
      process.removeListener('SIGTERM', onSignal);
      if (
        typeof process.stdin.setRawMode === 'function'
        && process.stdin.isTTY
        && Boolean((process.stdin as NodeJS.ReadStream).isRaw) !== wasRaw
      ) {
        process.stdin.setRawMode(wasRaw);
      }
      if (stopSession) {
        options.client.send('VOICE_SESSION_STOP', { session_id: options.sessionId });
      }
      process.stdout.write('\u001b[0m\u001b[?25h\u001b[?1049l');
      options.onClose?.();
      resolve(true);
    };

    const onKey = (_str: string, key: readline.Key) => {
      if (!key) return;
      if (key.name === 'escape' || key.name === 'q' || (key.ctrl && key.name === 'c')) {
        cleanup(true);
        return;
      }
      if (key.name === 'm') {
        muted = !muted;
        syncVoiceState();
        options.client.send('VOICE_MUTE', { session_id: options.sessionId, muted });
      }
    };

    const onSessionClosed = () => cleanup(false);
    const onDisconnected = () => cleanup(false);
    const onResize = () => render();
    const onSignal = () => cleanup(true);

    process.stdin.on('keypress', onKey);
    process.stdout.on('resize', onResize);
    process.on('SIGINT', onSignal);
    process.on('SIGTERM', onSignal);
    options.client.on('VOICE_SESSION_CLOSED', onSessionClosed);
    options.client.on('disconnected', onDisconnected);
    render();
  });
}
