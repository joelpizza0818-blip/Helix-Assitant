import test from 'node:test';
import assert from 'node:assert/strict';
import { Autocompleter, SLASH_COMMANDS } from '../src/ui/autocomplete';
import { formatSkill, formatMcp, highlightMentions, ORANGE } from '../src/ui/colors';
import { getAsciiLogo, getStatusBar, getVoiceIndicator, renderHeader } from '../src/ui/banner';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { discoverUserSkillNames } from '../src/skills/user-skill-discovery';
import { renderSubagentPanel } from '../src/commands/subagents';
import { grayscaleToAscii, renderJpegAsAscii } from '../src/ui/browser-ascii';
import { FixedBottomInput } from '../src/ui/fixed-input';
import { buildBooleanSettingsItems, HelixRepl } from '../src/ui/repl';
import { handleBrowserCommand } from '../src/commands/browser';
import { openInteractivePalette } from '../src/ui/command-palette';
import {
  createCollaborationNuclei,
  renderNucleiFrame,
} from '../src/ui/ascii-nucleus';
import { openAsciiCallPanel } from '../src/ui/call-panel';
import jpeg from 'jpeg-js';

test('Autocompleter suggests slash commands', () => {
  const completer = new Autocompleter();

  // Test slash prefix
  const [completions] = completer.completer('/');
  assert.ok(completions.includes('/create-skill'));
  assert.ok(completions.includes('/skill'));
  assert.ok(completions.includes('/mcp'));
  assert.ok(completions.includes('/create-mcp'));
  assert.ok(completions.includes('/browser'));
  assert.ok(completions.includes('/computer'));
  assert.ok(completions.includes('/screen'));
  assert.ok(completions.includes('/shell'));
  assert.ok(completions.includes('/files'));
  assert.ok(completions.includes('/web'));
  assert.ok(completions.includes('/subagents'));
  assert.ok(completions.includes('/config-apikey'));
  assert.ok(completions.includes('/show-apikey'));
  assert.ok(completions.includes('/microphone'));
  assert.ok(completions.includes('/help'));
  assert.ok(completions.includes('/tasks'));
  assert.ok(completions.includes('/models'));
  assert.ok(completions.includes('/status'));
  assert.ok(completions.includes('/clear'));
  assert.ok(!completions.includes('/call'));
  assert.ok(!completions.includes('/call-orquest'));
  assert.ok(!SLASH_COMMANDS.some(({ command }) =>
    command === '/call' || command === '/call-orquest'));
});

test('Subagent panel renders ASCII rows with current status and action', () => {
  const panel = renderSubagentPanel(
    [{ profile_id: 'flowbot', name: 'Flowbot', role: 'Browser automation' }],
    [{
      profile_id: 'flowbot',
      status: 'running',
      progress: 50,
      current_action: 'Opening browser',
    }],
  );

  assert.ok(panel.includes('+'));
  assert.ok(panel.includes('flowbot'));
  assert.ok(panel.includes('Flowbot'));
  assert.ok(panel.includes('RUNNING'));
  assert.ok(panel.includes('50%'));
  assert.ok(panel.includes('Opening browser'));
});

test('ASCII nuclei renderer fills a single-call frame with a centered, colored core', () => {
  const frame = renderNucleiFrame([{
    id: 'helix',
    aliases: ['helix'],
    type: 'stellar',
    colorScheme: 'default',
    state: 'SPEAKING',
    audioLevel: 0.8,
  }], 80, 24, 1.25);
  const plain = frame.replace(/\u001b\[[0-9;]*m|\u001b\[K/g, '');
  const lines = plain.split('\r\n');
  const occupied = lines.flatMap((line, row) =>
    [...line].flatMap((character, column) => character.trim() ? [[row, column] as const] : []),
  );

  assert.equal(lines.length, 24);
  assert.ok(occupied.length > 40);
  assert.ok(occupied.some(([, column]) => column > 25 && column < 55));
  assert.match(frame, /\u001b\[38;2;\d+;\d+;\d+m/);
});

test('Collaboration nuclei mirror GUI participant order, type, and color assignments', () => {
  const nuclei = createCollaborationNuclei([
    { id: 'agent-a', name: 'Agent A' },
    { id: 'agent-b', name: 'Agent B' },
    { id: 'agent-c', name: 'Agent C' },
  ]);

  assert.deepEqual(
    nuclei.map(({ id, type, colorScheme }) => [id, type, colorScheme]),
    [
      ['user', 'resonance', 'emerald'],
      ['helix', 'stellar', 'default'],
      ['agent-a', 'pulsar', 'ice'],
      ['agent-b', 'crystal', 'violet'],
      ['agent-c', 'plasma', 'emerald'],
    ],
  );

  const frame = renderNucleiFrame(nuclei, 100, 30, 2);
  assert.equal(frame.split('\r\n').length, 30);
  assert.match(frame, /\u001b\[38;2;\d+;\d+;\d+m/);
});

test('Call panel stops the voice session when an interactive terminal is unavailable', async () => {
  const stdinTTY = Object.getOwnPropertyDescriptor(process.stdin, 'isTTY');
  const stdoutTTY = Object.getOwnPropertyDescriptor(process.stdout, 'isTTY');
  const sent: Array<{ type: string; payload: unknown }> = [];
  let closed = false;
  Object.defineProperty(process.stdin, 'isTTY', { configurable: true, value: false });
  Object.defineProperty(process.stdout, 'isTTY', { configurable: true, value: false });
  try {
    const opened = await openAsciiCallPanel({
      client: { send: (type: string, payload: unknown) => { sent.push({ type, payload }); return true; } } as any,
      sessionId: 'cli_test_call',
      onClose: () => { closed = true; },
    });

    assert.equal(opened, false);
    assert.equal(closed, true);
    assert.deepEqual(sent, [{
      type: 'VOICE_SESSION_STOP',
      payload: { session_id: 'cli_test_call' },
    }]);
  } finally {
    if (stdinTTY) Object.defineProperty(process.stdin, 'isTTY', stdinTTY);
    else delete (process.stdin as NodeJS.ReadStream & { isTTY?: boolean }).isTTY;
    if (stdoutTTY) Object.defineProperty(process.stdout, 'isTTY', stdoutTTY);
    else delete (process.stdout as NodeJS.WriteStream & { isTTY?: boolean }).isTTY;
  }
});

test('Browser image renderer maps grayscale to a bounded ASCII frame', () => {
  assert.equal(
    grayscaleToAscii([[0, 255], [0, 255], [128, 64], [128, 64]], 2),
    '@ \n=#',
  );
});

test('Browser image renderer decodes JPEG frames and rejects invalid payloads', () => {
  const image = jpeg.encode({
    data: Buffer.from([255, 255, 255, 255]),
    width: 1,
    height: 1,
  }, 80);

  assert.equal(renderJpegAsAscii(image.data.toString('base64'), 1), ' ');
  assert.throws(() => renderJpegAsAscii('not-a-jpeg'), /valid, bounded Base64 JPEG/);
});

test('Autocompleter filters slash commands by prefix', () => {
  const completer = new Autocompleter();

  const [createMatches] = completer.completer('/create');
  assert.ok(createMatches.includes('/create-skill'));
  assert.ok(createMatches.includes('/create-mcp'));
  assert.ok(!createMatches.includes('/microphone'));

  const [micMatches] = completer.completer('/micro');
  assert.deepEqual(micMatches, ['/microphone']);
});

test('Autocompleter handles microphone sub-arguments', () => {
  const completer = new Autocompleter();

  const [micArgs] = completer.completer('/microphone ');
  assert.ok(micArgs.includes('/microphone enable'));
  assert.ok(micArgs.includes('/microphone disable'));
});

test('Autocompleter handles @skills and #mcps autocompletion', () => {
  const completer = new Autocompleter();
  // Inject mock skills and mcp tools
  (completer as any).skills = ['web-search', 'code-reviewer', 'email-assistant'];
  (completer as any).mcpTools = ['filesystem_read_file', 'github_create_issue'];

  // Test @ prefix
  const [atMatches] = completer.completer('@');
  assert.ok(atMatches.some((m: string) => m.includes('@web-search')));
  assert.ok(atMatches.some((m: string) => m.includes('@code-reviewer')));

  // Test @ partial query
  const [codeMatches] = completer.completer('Please run @code');
  assert.ok(codeMatches.some((m: string) => m.includes('@code-reviewer')));

  // Test # prefix
  const [hashMatches] = completer.completer('#');
  assert.ok(hashMatches.some((m: string) => m.includes('#filesystem_read_file')));

  // Test /skill sub-command
  const [skillSub] = completer.completer('/skill web');
  assert.deepEqual(skillSub, ['/skill web-search']);
});

test('User skill discovery is shallow, dynamic, and metadata-only', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'helix-cli-skills-'));
  try {
    fs.mkdirSync(path.join(root, 'meeting-notes'));
    fs.writeFileSync(
      path.join(root, 'meeting-notes', 'SKILL.md'),
      '---\nname: meeting-notes\n---\nSECRET_INSTRUCTIONS_SHOULD_NOT_BE_READ',
      'utf8',
    );
    fs.mkdirSync(path.join(root, 'not-a-skill.txt'));
    fs.mkdirSync(path.join(root, 'nested', 'hidden-skill'), { recursive: true });
    fs.writeFileSync(path.join(root, 'nested', 'hidden-skill', 'SKILL.md'), 'secret', 'utf8');
    fs.writeFileSync(path.join(root, 'README.md'), 'not a skill', 'utf8');

    assert.deepEqual(discoverUserSkillNames(root), ['meeting-notes']);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('Autocomplete merges default/remote skills with newly-created user skills', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'helix-cli-refresh-'));
  try {
    const completer = new Autocompleter(undefined, root);
    (completer as any).remoteSkills = ['coding'];
    (completer as any).skills = ['coding'];
    fs.mkdirSync(path.join(root, 'custom-review'));
    fs.writeFileSync(path.join(root, 'custom-review', 'SKILL.md'), '# user skill', 'utf8');

    const [matches] = completer.completer('@custom');
    assert.deepEqual(matches, ['@custom-review ']);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('Colors: formatSkill applies strong orange formatting', () => {
  const formatted = formatSkill('web-researcher');
  assert.ok(formatted.includes('@web-researcher'));
  // Verify it contains ANSI color escape sequence
  assert.ok(formatted.includes('\u001b['));
});

test('Colors: highlightMentions formats @skills and #mcps', () => {
  const input = 'Use @summarize and #filesystem_read to check this report';
  const highlighted = highlightMentions(input, ['summarize']);

  assert.ok(highlighted.includes('@summarize'));
  assert.ok(highlighted.includes('#filesystem_read'));
  assert.ok(highlighted.includes('\u001b['));
});

test('Banner: getAsciiLogo contains HELIX art', () => {
  const logo = getAsciiLogo();
  assert.ok(logo.length > 20);
  assert.ok(logo.includes('█') || logo.includes('ELIX'));
});

test('Banner: header keeps the logo and removes status and shortcut rows', () => {
  const lines: string[] = [];
  const originalLog = console.log;
  const originalRows = Object.getOwnPropertyDescriptor(process.stdout, 'rows');
  const originalColumns = Object.getOwnPropertyDescriptor(process.stdout, 'columns');
  console.log = (...args: unknown[]) => { lines.push(args.join(' ')); };
  Object.defineProperty(process.stdout, 'rows', { configurable: true, value: 24 });
  Object.defineProperty(process.stdout, 'columns', { configurable: true, value: 160 });
  try {
    renderHeader({
      connected: true,
      wsUrl: 'ws://127.0.0.1:8765',
      voiceEnabled: true,
      currentModel: 'gpt-4o',
    });
  } finally {
    console.log = originalLog;
    if (originalRows) {
      Object.defineProperty(process.stdout, 'rows', originalRows);
    } else {
      delete (process.stdout as NodeJS.WriteStream & { rows?: number }).rows;
    }
    if (originalColumns) {
      Object.defineProperty(process.stdout, 'columns', originalColumns);
    } else {
      delete (process.stdout as NodeJS.WriteStream & { columns?: number }).columns;
    }
  }

  const logoIndex = lines.findIndex((line) => line.includes('█'));
  assert.ok(logoIndex > 0);
  assert.equal(lines[logoIndex].split('\n').length, 8);
  assert.equal(lines[lines.length - 1], '');
  assert.doesNotMatch(lines.join('\n'), /CONECTADO|ctrl\+p/);
});

test('Banner: getStatusBar reflects connection and mic state', () => {
  const statusActive = getStatusBar({
    connected: true,
    wsUrl: 'ws://127.0.0.1:8765',
    voiceEnabled: true,
    isCapturingVoice: false,
    currentModel: 'gpt-4o',
    activeTasksCount: 0,
  });

  assert.ok(statusActive.includes('CONECTADO'));
  assert.ok(statusActive.includes('hey helix'));
  assert.ok(statusActive.includes('gpt-4o'));

  const statusInactive = getStatusBar({
    connected: false,
    wsUrl: 'ws://127.0.0.1:8765',
    voiceEnabled: false,
    isCapturingVoice: false,
  });

  assert.ok(statusInactive.includes('DESCONECTADO'));
  assert.ok(statusInactive.includes('Mic Off'));

  const statusCapturing = getStatusBar({
    connected: true,
    wsUrl: 'ws://127.0.0.1:8765',
    voiceEnabled: true,
    isCapturingVoice: true,
  });

  assert.ok(statusCapturing.includes('CAPTURANDO'));
});

test('Banner: getVoiceIndicator outputs proper badge', () => {
  assert.ok(getVoiceIndicator(true, true).includes('HEY HELIX'));
  assert.ok(getVoiceIndicator(false, true).includes('Mic Activo'));
  assert.ok(getVoiceIndicator(false, false).includes('Mic Inactivo'));
});

test('Fixed input redraw stays centered, bounded, and exposes the command palette shortcut', () => {
  const writes: string[] = [];
  const originalWrite = process.stdout.write;
  const originalIsTTY = Object.getOwnPropertyDescriptor(process.stdout, 'isTTY');
  Object.defineProperty(process.stdout, 'isTTY', { configurable: true, value: true });
  process.stdout.write = ((chunk: string | Uint8Array) => {
    writes.push(String(chunk));
    return true;
  }) as typeof process.stdout.write;

  try {
    let openedCommands = 0;
    const input = new FixedBottomInput({
      onSubmit: () => undefined,
      onInterrupt: () => undefined,
      onCommands: () => { openedCommands++; },
      getModelLabel: () => 'HELIX Auto',
      getAttachments: () => [],
    });
    (input as any).active = true;
    input.render();
    input.render();
    (input as any)._handleKeypress('\x10', { ctrl: true, name: 'p' });

    assert.equal(writes[1], '\r\x1b[2K\x1b[1A\r\x1b[2K');
    assert.ok(writes[0].includes('Pide algo a HELIX'));
    assert.ok(writes[0].includes('│'));
    const columns = Math.max(40, process.stdout.columns || 80);
    const boxWidth = Math.max(32, Math.min(96, columns - 8));
    const leftPadding = Math.floor((columns - boxWidth) / 2);
    const visibleRows = writes[0].split('\n').map((line) => (
      line.replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, '')
    ));
    assert.equal(visibleRows.length, 2);
    assert.ok(visibleRows.every((line) => line.length === leftPadding + boxWidth));
    assert.ok(visibleRows.every((line) => line[leftPadding] === '│' && line.endsWith('│')));
    assert.equal(openedCommands, 1);
  } finally {
    process.stdout.write = originalWrite;
    if (originalIsTTY) {
      Object.defineProperty(process.stdout, 'isTTY', originalIsTTY);
    } else {
      delete (process.stdout as NodeJS.WriteStream & { isTTY?: boolean }).isTTY;
    }
  }
});

test('Startup input waits for HELIX, blocks typing, then expands for the conversation', async () => {
  const writes: string[] = [];
  const originalWrite = process.stdout.write;
  const originalIsTTY = Object.getOwnPropertyDescriptor(process.stdout, 'isTTY');
  const originalColumns = Object.getOwnPropertyDescriptor(process.stdout, 'columns');
  Object.defineProperty(process.stdout, 'isTTY', { configurable: true, value: true });
  Object.defineProperty(process.stdout, 'columns', { configurable: true, value: 160 });
  process.stdout.write = ((chunk: string | Uint8Array) => {
    writes.push(String(chunk));
    return true;
  }) as typeof process.stdout.write;

  try {
    let disabled = true;
    let interrupted = false;
    const submitted: string[] = [];
    const input = new FixedBottomInput({
      onSubmit: (text) => { submitted.push(text); },
      onInterrupt: () => { interrupted = true; },
      isDisabled: () => disabled,
      getPlaceholder: () => disabled
        ? 'Waiting for Helix device...'
        : 'Pide algo a HELIX o escribe /commands',
      getModelLabel: () => 'HELIX Auto',
      getAttachments: () => [],
    });
    (input as any).active = true;
    input.render();
    input['_handleKeypress']('x', { name: 'x' } as any);
    input['_handleKeypress']('\r', { name: 'return' } as any);
    input['_handleKeypress']('\x03', { ctrl: true, name: 'c' } as any);

    assert.ok(writes[0].includes('Waiting for Helix device...'));
    assert.equal((input as any).buffer, '');
    assert.deepEqual(submitted, []);
    assert.equal(interrupted, true);

    disabled = false;
    input.render();
    input['_handleKeypress']('h', { name: 'h' } as any);
    input['_handleKeypress']('\r', { name: 'return' } as any);

    assert.deepEqual(submitted, ['h']);
    assert.equal((input as any).conversationStarted, true);
    const conversationRows = writes[writes.length - 1].split('\n').map((line) => (
      line.replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, '')
    ));
    assert.ok(conversationRows[0].startsWith('    │'));
    assert.ok(conversationRows[0].length > 96);
  } finally {
    process.stdout.write = originalWrite;
    if (originalIsTTY) {
      Object.defineProperty(process.stdout, 'isTTY', originalIsTTY);
    } else {
      delete (process.stdout as NodeJS.WriteStream & { isTTY?: boolean }).isTTY;
    }
    if (originalColumns) {
      Object.defineProperty(process.stdout, 'columns', originalColumns);
    } else {
      delete (process.stdout as NodeJS.WriteStream & { columns?: number }).columns;
    }
  }
});

test('Command palette opens a centered overlay and restores the terminal screen', async () => {
  const writes: string[] = [];
  const originalWrite = process.stdout.write;
  const originalStdoutIsTTY = Object.getOwnPropertyDescriptor(process.stdout, 'isTTY');
  const originalStdinIsTTY = Object.getOwnPropertyDescriptor(process.stdin, 'isTTY');
  const originalSetRawMode = (process.stdin as any).setRawMode;
  const hadOwnSetRawMode = Object.prototype.hasOwnProperty.call(process.stdin, 'setRawMode');

  Object.defineProperty(process.stdout, 'isTTY', { configurable: true, value: true });
  Object.defineProperty(process.stdin, 'isTTY', { configurable: true, value: true });
  (process.stdin as any).setRawMode = () => process.stdin;
  process.stdout.write = ((chunk: string | Uint8Array) => {
    writes.push(String(chunk));
    return true;
  }) as typeof process.stdout.write;

  try {
    const columns = process.stdout.columns || 80;
    const rows = process.stdout.rows || 24;
    const palettePromise = openInteractivePalette({
      title: 'Commands',
      items: [
        { id: 'first', section: 'General', label: 'First command' },
        { id: 'second', section: 'General', label: 'Second command' },
      ],
    });

    assert.ok(writes.join('').includes('\x1b[?1049h\x1b[?25l'));
    assert.ok(writes.join('').includes('\x1b[2J'));
    assert.ok(writes.join('').includes('Commands'));
    const panelWidth = Math.max(12, Math.min(84, columns - 4));
    const position = /^\x1b\[(\d+);(\d+)H/.exec(writes[2]);
    assert.ok(position);
    assert.equal(Number(position[2]), Math.max(1, Math.floor((columns - panelWidth) / 2) + 1));
    assert.ok(Number(position[1]) <= Math.max(1, Math.floor(rows / 2)));

    const resizeStart = writes.length;
    process.stdout.emit('resize');
    assert.ok(writes.slice(resizeStart).some((write) => write.includes('\x1b[2J')));

    process.stdin.emit('keypress', '', { name: 'down' } as any);
    process.stdin.emit('keypress', '', { name: 'return' } as any);

    assert.equal((await palettePromise)?.id, 'second');
    assert.ok(writes.join('').includes('\x1b[?25h\x1b[?1049l'));
  } finally {
    process.stdin.pause();
    process.stdout.write = originalWrite;
    if (originalStdoutIsTTY) {
      Object.defineProperty(process.stdout, 'isTTY', originalStdoutIsTTY);
    } else {
      delete (process.stdout as NodeJS.WriteStream & { isTTY?: boolean }).isTTY;
    }
    if (originalStdinIsTTY) {
      Object.defineProperty(process.stdin, 'isTTY', originalStdinIsTTY);
    } else {
      delete (process.stdin as NodeJS.ReadStream & { isTTY?: boolean }).isTTY;
    }
    if (hadOwnSetRawMode) {
      (process.stdin as any).setRawMode = originalSetRawMode;
    } else {
      delete (process.stdin as any).setRawMode;
    }
  }
});

test('CLI settings sync reads preferences without mutating desktop-wide settings', async () => {
  const repl = new HelixRepl({ wsUrl: 'ws://127.0.0.1:8765' });
  const savedSettings: unknown[] = [];
  (repl as any).client = {
    connected: true,
    getSettings: async () => ({ voice_enabled: false, default_model: 'gpt-4o' }),
    getProviders: async () => [],
    saveSettings: async (settings: unknown) => { savedSettings.push(settings); },
  };

  await (repl as any)._syncSettings();

  assert.deepEqual(savedSettings, []);
});

test('Settings palette exposes GUI boolean controls but excludes credentials and policy enums', () => {
  const items = buildBooleanSettingsItems({
    camera_enabled: true,
    screen_context_enabled: false,
    continuous_screen_vision_enabled: false,
    sandbox_enabled: true,
    voice_enabled: true,
    api_key_configured: true,
    permissions_mode: 'ALLOW_ALL',
  });
  const ids = items.map((item) => item.id);

  assert.ok(ids.includes('setting:camera_enabled'));
  assert.ok(ids.includes('setting:screen_context_enabled'));
  assert.ok(ids.includes('setting:continuous_screen_vision_enabled'));
  assert.ok(ids.includes('setting:sandbox_enabled'));
  assert.ok(ids.includes('setting:voice_enabled'));
  assert.ok(!ids.includes('setting:api_key_configured'));
  assert.ok(!ids.includes('setting:permissions_mode'));
});

test('Tool shortcuts route through the agent pipeline with existing guardrails', () => {
  const repl = new HelixRepl({ wsUrl: 'ws://127.0.0.1:8765' });
  const sentPrompts: string[] = [];
  (repl as any).client = {
    connected: true,
    sendUserText: (text: string) => {
      sentPrompts.push(text);
      return true;
    },
  };
  (repl as any)._writeOut = () => undefined;

  (repl as any)._sendToolCommand('/shell', 'inspect the test setup');
  (repl as any)._sendToolCommand('/screen', 'read the visible error');

  assert.match(sentPrompts[0], /terminal.*política de confirmación y sandbox configurada/);
  assert.match(sentPrompts[1], /solo si están habilitadas/);
});

test('Unknown commands use the input-safe output path', async () => {
  const repl = new HelixRepl({ wsUrl: 'ws://127.0.0.1:8765' });
  const output: string[] = [];
  const directLogs: string[] = [];
  const originalLog = console.log;
  (repl as any).client = { connected: true, isStarting: false };
  (repl as any)._writeOut = (text: string) => { output.push(text); };
  (repl as any)._promptUser = () => undefined;
  console.log = (...args: unknown[]) => { directLogs.push(args.join(' ')); };

  try {
    await (repl as any)._handleInputLine('/not-a-command');
  } finally {
    console.log = originalLog;
  }

  assert.match(output.join(''), /Comando desconocido: "\/not-a-command"/);
  assert.deepEqual(directLogs, []);
});

test('Browser open reports a failed send instead of claiming success', async () => {
  const output: string[] = [];
  const originalLog = console.log;
  console.log = (...args: unknown[]) => { output.push(args.join(' ')); };
  try {
    await handleBrowserCommand({ sendUserText: () => false } as any, 'open https://example.com');
  } finally {
    console.log = originalLog;
  }

  assert.ok(output.some((line) => line.includes('No se pudo enviar la solicitud')));
  assert.ok(!output.some((line) => line.includes('Comando enviado al agente')));
});

test('Launcher: probePort resolves false on closed random port', async () => {
  const { probePort, isAgentStarting, findPythonExecutable } = await import('../src/client/agent-launcher');
  // Port 59123 should be closed
  const isListening = await probePort(59123, '127.0.0.1', 200);
  assert.equal(isListening, false);
  assert.equal(isAgentStarting(), false);
  const pythonExec = findPythonExecutable(process.cwd());
  assert.ok(pythonExec.length > 0);
});

test('CLI: run without arguments prints helpful error and exits with code 1', async () => {
  const { execSync } = await import('node:child_process');
  const path = await import('node:path');
  const binPath = path.resolve(__dirname, '../bin/helix.js');
  try {
    execSync(`node "${binPath}" run`, { encoding: 'utf-8', stdio: ['pipe', 'pipe', 'pipe'] });
    assert.fail('Should have exited with code 1');
  } catch (err: any) {
    assert.equal(err.status, 1);
    const stderr = err.stderr.toString('utf-8');
    assert.ok(stderr.includes('Debes proporcionar un prompt'));
  }
});

test('CLI help does not expose the default WebSocket authentication token', async () => {
  const { execSync } = await import('node:child_process');
  const path = await import('node:path');
  const binPath = path.resolve(__dirname, '../bin/helix.js');
  const help = execSync(`node "${binPath}" --help`, { encoding: 'utf-8' });

  assert.match(help, /--token <token>/);
  assert.doesNotMatch(help, /--token <token>[\s\S]{0,180}default:/i);
});

test('CLI: run with piped UTF-8 Spanish text with BOM is decoded cleanly', async () => {
  const { spawn } = await import('node:child_process');
  const path = await import('node:path');
  const binPath = path.resolve(__dirname, '../bin/helix.js');

  const child = spawn('node', [binPath, 'run'], {
    stdio: ['pipe', 'pipe', 'pipe'],
  });

  // Write UTF-8 BOM + Spanish text with accents
  const payload = Buffer.concat([
    Buffer.from([0xef, 0xbb, 0xbf]),
    Buffer.from('¿Cuál es la configuración actual?', 'utf-8'),
  ]);

  child.stdin.write(payload);
  child.stdin.end();

  let stdout = '';
  let stderr = '';
  child.stdout.on('data', (d) => { stdout += d.toString('utf-8'); });
  child.stderr.on('data', (d) => { stderr += d.toString('utf-8'); });

  await new Promise<void>((resolve) => {
    child.on('close', () => {
      assert.ok(stdout.includes('¿Cuál es la configuración actual?'));
      resolve();
    });
  });
});



test('Markdown: formatTerminalMarkdown parses bold, headers and bullets cleanly', async () => {
  const { formatTerminalMarkdown } = await import('../src/ui/markdown');
  const raw = '# Resumen\n\nAquí hay **texto importante** y un *detalle*:\n* Primer punto\n* Segundo punto\n`código`';

  // Rich format
  const formatted = formatTerminalMarkdown(raw);
  assert.ok(!formatted.includes('**texto importante**'));
  assert.ok(formatted.includes('texto importante'));
  assert.ok(formatted.includes('• Primer punto'));

  // Plain format
  const plain = formatTerminalMarkdown(raw, true);
  assert.ok(!plain.includes('**'));
  assert.ok(!plain.includes('* Primer punto'));
  assert.ok(plain.includes('- Primer punto'));
  assert.ok(plain.includes('texto importante'));
  assert.ok(plain.includes('RESUMEN'));
});
