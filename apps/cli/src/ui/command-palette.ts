import readline from 'readline';
import chalk from 'chalk';

export interface PaletteItem {
  id: string;
  section: string;
  label: string;
  rightText?: string;
  description?: string;
  insertOnly?: boolean;
}

export interface PaletteOptions {
  title: string;
  items: PaletteItem[];
  footerHint?: string;
  onLeftRight?: (item: PaletteItem, direction: 'left' | 'right') => Promise<string | void> | string | void;
}

export async function openInteractivePalette(options: PaletteOptions): Promise<PaletteItem | null> {
  if (!process.stdin.isTTY || !process.stdout.isTTY) {
    return null;
  }

  return new Promise((resolve) => {
    let search = '';
    let selectedIndex = 0;
    let renderedRect: { top: number; left: number; width: number; height: number } | null = null;
    const overlayColor = '#090A0D';
    const panelColor = '#141417';

    const getFiltered = (): PaletteItem[] => {
      const q = search.trim().toLowerCase();
      if (!q) return options.items;
      return options.items.filter(
        (item) =>
          item.label.toLowerCase().includes(q)
          || item.section.toLowerCase().includes(q)
          || (item.description || '').toLowerCase().includes(q),
      );
    };

    const drawBackdrop = () => {
      const cols = Math.max(1, process.stdout.columns || 80);
      const rows = Math.max(1, process.stdout.rows || 24);
      const background = chalk.bgHex(overlayColor)(' '.repeat(cols));
      let frame = '\x1b[2J';
      for (let row = 1; row <= rows; row++) {
        frame += `\x1b[${row};1H${background}`;
      }
      process.stdout.write(frame);
      renderedRect = null;
    };

    const clearRendered = () => {
      if (!renderedRect) return;
      const background = chalk.bgHex(overlayColor)(' '.repeat(renderedRect.width));
      let clearFrame = '';
      for (let row = 0; row < renderedRect.height; row++) {
        clearFrame += `\x1b[${renderedRect.top + row};${renderedRect.left}H${background}`;
      }
      process.stdout.write(clearFrame);
      renderedRect = null;
    };

    const render = () => {
      const cols = Math.max(1, process.stdout.columns || 80);
      const rows = Math.max(1, process.stdout.rows || 24);
      const panelWidth = Math.max(12, Math.min(84, cols - 4));
      const innerWidth = Math.max(8, panelWidth - 4);
      const filtered = getFiltered();
      if (selectedIndex >= filtered.length) selectedIndex = Math.max(0, filtered.length - 1);

      const bgPanel = chalk.bgHex(panelColor);
      const panelLine = (content: string, visibleLen: number, isHighlight = false): string => {
        const clippedLength = Math.min(innerWidth, visibleLen);
        const pad = Math.max(0, innerWidth - clippedLength);
        const lineContent = `${content}${' '.repeat(pad)}`;
        if (isHighlight) {
          return `  ${chalk.bgHex('#F4A261').hex(panelColor)(` ${lineContent} `)}`;
        }
        return `  ${bgPanel(` ${lineContent} `)}`;
      };

      const out: string[] = [];
      const topLeft = options.title.slice(0, Math.max(1, innerWidth - 5));
      const topRight = 'esc';
      const topGap = Math.max(1, innerWidth - topLeft.length - topRight.length);
      out.push(
        panelLine(`${chalk.bold.white(topLeft)}${' '.repeat(topGap)}${chalk.gray(topRight)}`, topLeft.length + topGap + topRight.length),
      );

      const searchDisplay = (search || 'Search').slice(0, innerWidth);
      const searchStyled = search ? chalk.white(searchDisplay) : chalk.gray(searchDisplay);
      out.push(panelLine(searchStyled, searchDisplay.length));

      let lastSection = '';
      const maxVisible = Math.max(1, Math.min(10, Math.floor((rows - 5) / 2)));
      const start = Math.max(0, Math.min(selectedIndex - Math.floor(maxVisible / 2), Math.max(0, filtered.length - maxVisible)));
      const windowItems = filtered.slice(start, start + maxVisible);

      for (let i = 0; i < windowItems.length; i++) {
        const flatIdx = start + i;
        const item = windowItems[i];
        if (item.section !== lastSection) {
          lastSection = item.section;
          const section = item.section.slice(0, innerWidth);
          out.push(panelLine(chalk.hex('#EE6018').bold(section), section.length));
        }
        const isSelected = flatIdx === selectedIndex;
        const bullet = isSelected ? '• ' : '  ';
        const right = (item.rightText || item.description || '')
          .slice(0, Math.max(0, Math.floor(innerWidth * 0.4)));
        const maxLeft = Math.max(1, innerWidth - bullet.length - right.length - 1);
        const left = item.label.slice(0, maxLeft);
        const gap = Math.max(1, innerWidth - bullet.length - left.length - right.length);
        const contentLength = bullet.length + left.length + gap + right.length;

        if (isSelected) {
          const lineText = `${bullet}${left}${' '.repeat(gap)}${right}`;
          out.push(panelLine(chalk.bold(lineText), contentLength, true));
        } else {
          const lineText = `${bullet}${chalk.white(left)}${' '.repeat(gap)}${chalk.gray(right)}`;
          out.push(panelLine(lineText, contentLength));
        }
      }

      if (filtered.length === 0) {
        const emptyMessage = 'No matching commands'.slice(0, innerWidth);
        out.push(panelLine(chalk.gray(emptyMessage), emptyMessage.length));
      }

      const footer = (options.footerHint || '↑/↓ navigate  enter select  esc close').slice(0, innerWidth);
      out.push(panelLine(chalk.gray(footer), footer.length));

      clearRendered();
      const top = Math.max(1, Math.floor((rows - out.length) / 4) + 1);
      const left = Math.max(1, Math.floor((cols - panelWidth) / 2) + 1);
      let frame = '';
      out.forEach((line, index) => {
        frame += `\x1b[${top + index};${left}H${line}`;
      });
      process.stdout.write(frame);
      renderedRect = { top, left, width: panelWidth, height: out.length };
    };

    readline.emitKeypressEvents(process.stdin);
    const wasRaw = Boolean((process.stdin as NodeJS.ReadStream).isRaw);
    if (typeof process.stdin.setRawMode === 'function') {
      process.stdin.setRawMode(true);
    }
    process.stdin.resume();

    const cleanup = () => {
      process.stdin.removeListener('keypress', onKeypress);
      if (typeof process.stdin.setRawMode === 'function') {
        try {
          process.stdin.setRawMode(wasRaw);
        } catch {}
      }
      process.stdout.removeListener('resize', onResize);
      process.stdout.write('\x1b[?25h\x1b[?1049l');
    };

    const onResize = () => {
      drawBackdrop();
      render();
    };

    const onKeypress = async (str: string, key: readline.Key) => {
      if (!key) return;
      const filtered = getFiltered();

      if (key.name === 'escape' || (key.ctrl && key.name === 'c')) {
        cleanup();
        resolve(null);
        return;
      }
      if (key.name === 'up') {
        if (filtered.length > 0) {
          selectedIndex = (selectedIndex - 1 + filtered.length) % filtered.length;
          render();
        }
        return;
      }
      if (key.name === 'down') {
        if (filtered.length > 0) {
          selectedIndex = (selectedIndex + 1) % filtered.length;
          render();
        }
        return;
      }
      if ((key.name === 'left' || key.name === 'right') && options.onLeftRight && filtered[selectedIndex]) {
        const updated = await options.onLeftRight(filtered[selectedIndex], key.name);
        if (typeof updated === 'string') {
          filtered[selectedIndex].rightText = updated;
        }
        render();
        return;
      }
      if (key.name === 'return' || key.name === 'enter') {
        const chosen = filtered[selectedIndex] || null;
        cleanup();
        resolve(chosen);
        return;
      }
      if (key.name === 'backspace') {
        if (search.length > 0) {
          search = search.slice(0, -1);
          selectedIndex = 0;
          render();
        }
        return;
      }
      if (str && !key.ctrl && !key.meta && str >= ' ' && str !== '\x7f') {
        search += str;
        selectedIndex = 0;
        render();
      }
    };

    process.stdin.on('keypress', onKeypress);
    process.stdout.on('resize', onResize);
    process.stdout.write('\x1b[?1049h\x1b[?25l');
    drawBackdrop();
    render();
  });
}
