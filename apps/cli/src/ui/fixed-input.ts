import readline from 'readline';
import chalk from 'chalk';
import { summarizeLongPrompt } from './diff-renderer';

export interface FixedInputAttachment {
  name: string;
  mime_type: string;
  size: number;
  data_base64: string;
  isImage: boolean;
}

export interface FixedInputOptions {
  onSubmit: (text: string) => Promise<void> | void;
  onInterrupt: () => void;
  onCommands?: () => Promise<void> | void;
  onComplete?: (line: string) => [string[], string];
  onGoalKey?: (action: 'pause_toggle' | 'stop') => boolean;
  isDisabled?: () => boolean;
  getPlaceholder?: () => string;
  getModelLabel: () => string;
  getAttachments: () => FixedInputAttachment[];
}

export class FixedBottomInput {
  private buffer = '';
  private cursor = 0;
  private history: string[] = [];
  private historyIdx = -1;
  private paused = false;
  private active = false;
  private conversationStarted = false;
  private isRendered = false;
  private keypressHandler: ((str: string, key: readline.Key) => void) | null = null;
  private resizeHandler: (() => void) | null = null;

  constructor(private readonly options: FixedInputOptions) {}

  public start(): void {
    if (this.active || !process.stdin.isTTY || !process.stdout.isTTY) return;
    this.active = true;
    readline.emitKeypressEvents(process.stdin);
    if (typeof process.stdin.setRawMode === 'function') {
      process.stdin.setRawMode(true);
    }
    process.stdin.resume();

    this.render();

    this.keypressHandler = (str: string, key: readline.Key) => {
      if (this.paused) return;
      this._handleKeypress(str, key);
    };
    this.resizeHandler = () => {
      if (this.paused) return;
      this.render();
    };

    process.stdin.on('keypress', this.keypressHandler);
    process.stdout.on('resize', this.resizeHandler);
  }

  public pause(): void {
    this.eraseBar();
    this.paused = true;
    if (this.keypressHandler) {
      process.stdin.removeListener('keypress', this.keypressHandler);
    }
    if (process.stdin.isTTY && typeof process.stdin.setRawMode === 'function') {
      try {
        process.stdin.setRawMode(false);
      } catch {}
    }
  }

  public resume(): void {
    if (!this.active || !process.stdin.isTTY || !process.stdout.isTTY) return;
    this.paused = false;
    readline.emitKeypressEvents(process.stdin);
    if (typeof process.stdin.setRawMode === 'function') {
      process.stdin.setRawMode(true);
    }
    process.stdin.resume();
    if (this.keypressHandler) {
      process.stdin.removeListener('keypress', this.keypressHandler);
      process.stdin.on('keypress', this.keypressHandler);
    }
    this.render();
  }

  public stop(): void {
    this.eraseBar();
    this.active = false;
    this.paused = true;
    if (this.keypressHandler) {
      process.stdin.removeListener('keypress', this.keypressHandler);
      this.keypressHandler = null;
    }
    if (this.resizeHandler) {
      process.stdout.removeListener('resize', this.resizeHandler);
      this.resizeHandler = null;
    }
    if (process.stdin.isTTY && typeof process.stdin.setRawMode === 'function') {
      try {
        process.stdin.setRawMode(false);
      } catch {}
    }
  }

  public setText(value: string): void {
    this.buffer = value;
    this.cursor = value.length;
    this.render();
  }

  public eraseBar(): void {
    if (!this.isRendered || !process.stdout.isTTY) return;
    process.stdout.write('\r\x1b[2K\x1b[1A\r\x1b[2K');
    this.isRendered = false;
  }

  public writeAbove(text: string): void {
    if (!this.active || this.paused || !process.stdout.isTTY) {
      process.stdout.write(text);
      return;
    }
    this.eraseBar();
    const normalized = text.replace(/\r/g, '');
    process.stdout.write(normalized.endsWith('\n') ? normalized : `${normalized}\n`);
    this.render();
  }

  public render(): void {
    if (!this.active || this.paused || !process.stdout.isTTY) return;
    this.eraseBar();

    const cols = Math.max(40, process.stdout.columns || 80);
    const boxWidth = this.conversationStarted
      ? Math.max(32, Math.min(120, cols - 8))
      : Math.max(32, Math.min(96, cols - 8));
    const innerWidth = boxWidth - 2;
    const leftPadding = this.conversationStarted ? 4 : Math.max(0, Math.floor((cols - boxWidth) / 2));
    const inputDisabled = Boolean(this.options.isDisabled?.());

    const attachments = this.options.getAttachments();
    const attachBadge = attachments.length > 0
      ? attachments.map((a) => `${a.isImage ? '[img]' : '[file]'} ${a.name}`).join(' ') + ' '
      : '';

    const summarized = summarizeLongPrompt(this.buffer);
    const isSummarized = summarized !== this.buffer.replace(/\r\n/g, '\n');
    const displayBuffer = isSummarized ? summarized : this.buffer;
    const visibleCursor = isSummarized ? displayBuffer.length : this.cursor;

    const visibleAttachmentBadge = attachBadge.slice(0, Math.max(0, innerWidth - 8));
    const prefixLength = 3 + visibleAttachmentBadge.length;
    const maxInputChars = Math.max(1, innerWidth - prefixLength - 1);
    const scrollOffset = Math.max(0, visibleCursor - maxInputChars + 1);
    const slice = displayBuffer.slice(scrollOffset, scrollOffset + maxInputChars);
    const relCursor = Math.max(0, Math.min(slice.length, visibleCursor - scrollOffset));

    const before = slice.slice(0, relCursor);
    const atCursor = slice[relCursor] || ' ';
    const after = slice.slice(relCursor + 1);

    const placeholderText = this.buffer.length === 0
      ? (this.options.getPlaceholder?.() || 'Pide algo a HELIX o escribe /commands')
        .slice(0, Math.max(0, maxInputChars - 1))
      : '';
    const emptyPlaceholder = placeholderText ? chalk.gray(placeholderText) : '';
    const leftMarker = chalk.hex('#EE6018')('│');
    const rightMarker = chalk.hex('#3B3D45')('│');
    const panelBackground = chalk.bgHex('#15161B');
    const promptMarker = chalk.hex('#EE6018').bold('›');
    const attachmentLabel = visibleAttachmentBadge ? chalk.hex('#F4A261')(visibleAttachmentBadge) : '';
    const cursor = inputDisabled ? chalk.gray(atCursor) : chalk.bgHex('#EE6018').black(atCursor);
    const inputContentLength = prefixLength + before.length + 1 + after.length + placeholderText.length;
    const inputPadding = Math.max(0, innerWidth - inputContentLength - 1);
    const inputContent = ` ${promptMarker} ${attachmentLabel}${chalk.white(before)}${cursor}${chalk.white(after)}${emptyPlaceholder}${' '.repeat(inputPadding)} `;
    const framePrefix = ' '.repeat(leftPadding);
    const inputLine = `${framePrefix}${leftMarker}${panelBackground(inputContent)}${rightMarker}`;

    const footerHint = innerWidth < 50 ? 'enter · ctrl+p' : 'enter enviar · ctrl+p comandos';
    const modelLabel = `HELIX · ${this.options.getModelLabel() || 'Auto'}`;
    const footerContentWidth = innerWidth - 2;
    const maxModelLabelLength = Math.max(1, footerContentWidth - footerHint.length - 1);
    const clippedModelLabel = modelLabel.length > maxModelLabelLength
      ? `${modelLabel.slice(0, maxModelLabelLength - 1)}…`
      : modelLabel;
    const footerGap = Math.max(1, footerContentWidth - footerHint.length - clippedModelLabel.length);
    const footerContent = ` ${chalk.gray(clippedModelLabel)}${' '.repeat(footerGap)}${chalk.gray(footerHint)} `;
    const footerLine = `${framePrefix}${leftMarker}${panelBackground(footerContent)}${rightMarker}`;

    process.stdout.write(`${inputLine}\n${footerLine}`);
    this.isRendered = true;
  }

  private _handleKeypress(str: string, key: readline.Key): void {
    if (!key) return;

    if (this.options.isDisabled?.()) {
      if (key.ctrl && key.name === 'c') {
        this.options.onInterrupt();
      }
      return;
    }

    if (key.ctrl && key.name === 'c') {
      this.options.onInterrupt();
      return;
    }

    if (key.ctrl && key.name === 'p' && this.options.onCommands) {
      void this.options.onCommands();
      return;
    }

    if (key.name === 'escape' && this.options.onGoalKey?.('stop')) {
      return;
    }

    if (str === 'k' && this.buffer.length === 0 && this.options.onGoalKey?.('pause_toggle')) {
      return;
    }

    if (key.name === 'return' || key.name === 'enter') {
      if (key.shift) {
        this._insertAtCursor('\n');
        return;
      }
      const text = this.buffer.trim();
      if (text) this.conversationStarted = true;
      this.buffer = '';
      this.cursor = 0;
      this.historyIdx = -1;
      if (text) {
        this.history.unshift(text);
        if (this.history.length > 100) this.history.pop();
      }
      this.render();
      void this.options.onSubmit(text);
      return;
    }

    if (key.name === 'tab' && this.options.onComplete) {
      const [hits] = this.options.onComplete(this.buffer);
      if (hits.length === 1) {
        this.buffer = hits[0];
        this.cursor = this.buffer.length;
        this.render();
      } else if (hits.length > 1) {
        this.writeAbove(`  ${chalk.gray(hits.slice(0, 8).join('  '))}\n`);
      }
      return;
    }

    if (key.name === 'backspace') {
      if (this.cursor > 0) {
        this.buffer = this.buffer.slice(0, this.cursor - 1) + this.buffer.slice(this.cursor);
        this.cursor--;
        this.render();
      }
      return;
    }

    if (key.name === 'delete') {
      if (this.cursor < this.buffer.length) {
        this.buffer = this.buffer.slice(0, this.cursor) + this.buffer.slice(this.cursor + 1);
        this.render();
      }
      return;
    }

    if (key.name === 'left') {
      if (this.cursor > 0) {
        this.cursor--;
        this.render();
      }
      return;
    }

    if (key.name === 'right') {
      if (this.cursor < this.buffer.length) {
        this.cursor++;
        this.render();
      }
      return;
    }

    if (key.name === 'home' || (key.ctrl && key.name === 'a')) {
      this.cursor = 0;
      this.render();
      return;
    }

    if (key.name === 'end' || (key.ctrl && key.name === 'e')) {
      this.cursor = this.buffer.length;
      this.render();
      return;
    }

    if (key.name === 'up') {
      if (this.history.length > 0 && this.historyIdx < this.history.length - 1) {
        this.historyIdx++;
        this.buffer = this.history[this.historyIdx];
        this.cursor = this.buffer.length;
        this.render();
      }
      return;
    }

    if (key.name === 'down') {
      if (this.historyIdx > 0) {
        this.historyIdx--;
        this.buffer = this.history[this.historyIdx];
        this.cursor = this.buffer.length;
      } else if (this.historyIdx === 0) {
        this.historyIdx = -1;
        this.buffer = '';
        this.cursor = 0;
      }
      this.render();
      return;
    }

    if (str && !key.ctrl && !key.meta && str >= ' ' && str !== '\x7f') {
      this._insertAtCursor(str);
    }
  }

  private _insertAtCursor(text: string): void {
    this.buffer = this.buffer.slice(0, this.cursor) + text + this.buffer.slice(this.cursor);
    this.cursor += text.length;
    this.render();
  }
}
