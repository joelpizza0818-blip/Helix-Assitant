import chalk from 'chalk';
import type { AgentClient } from '../client/agent-client';
import { formatSkill, formatMcp, ORANGE, CYAN, MAGENTA, DIM } from './colors';
import { discoverUserSkillNames, getUserSkillsDirectory } from '../skills/user-skill-discovery';

export interface CommandDefinition {
  command: string;
  description: string;
  usage?: string;
}

export const SLASH_COMMANDS: CommandDefinition[] = [
  { command: '/create-skill', description: 'Crear una nueva skill interactiva para HELIX' },
  { command: '/skill', description: 'Listar o inspeccionar skills registradas', usage: '/skill [nombre]' },
  { command: '/mcp', description: 'Listar servidores MCP y sus herramientas', usage: '/mcp [defaults]' },
  { command: '/create-mcp', description: 'Registrar y configurar un nuevo servidor MCP' },
  { command: '/browser', description: 'Ver estado, abrir URLs o alternar la vista ASCII', usage: '/browser [open <url>|live [on|off]]' },
  { command: '/computer', description: 'Enviar una tarea al control del escritorio', usage: '/computer <tarea>' },
  { command: '/screen', description: 'Pedir inspección de pantalla (si está habilitada)', usage: '/screen <qué inspeccionar>' },
  { command: '/shell', description: 'Enviar una tarea a las herramientas de terminal con permisos HELIX', usage: '/shell <tarea>' },
  { command: '/files', description: 'Enviar una tarea a las herramientas de archivos', usage: '/files <tarea>' },
  { command: '/web', description: 'Investigar una consulta en la web', usage: '/web <consulta>' },
  { command: '/subagents', description: 'Ver el panel ASCII o chatear con un subagente', usage: '/subagents [list|chat <id> <mensaje>]' },
  { command: '/config-apikey', description: 'Configurador interactivo de API Keys (OpenAI, Anthropic, Gemini, etc.)' },
  { command: '/show-apikey', description: 'Ver estado y validez de las API Keys configuradas' },
  { command: '/microphone', description: 'Ver o alternar estado del micrófono', usage: '/microphone [enable|disable]' },
  { command: '/tasks', description: 'Ver tareas activas y recientes del agente' },
  { command: '/model', description: 'Ver o cambiar el modelo activo (free/local/cloud)', usage: '/model [list|set <id>|effort <low|medium|high>]' },
  { command: '/models', description: 'Listar modelos disponibles de proveedores configurados' },
  { command: '/memory', description: 'Ver estadísticas del harness de aprendizaje adaptativo', usage: '/memory [stats|rules|reset]' },
  { command: '/status', description: 'Mostrar resumen del estado del sistema' },
  { command: '/providers', description: 'Ver proveedores configurados y salud de sus claves' },
  { command: '/capabilities', description: 'Ver capacidades activas: sandbox, subagentes, voz y browser' },
  { command: '/settings', description: 'Ver configuración efectiva sin exponer secretos' },
  { command: '/clear', description: 'Limpiar pantalla y restaurar el banner de HELIX' },
  { command: '/stop', description: 'Parada de emergencia de todas las tareas activas' },
  { command: '/help', description: 'Mostrar ayuda de comandos y atajos' },
  { command: '/commands', description: 'Abrir selector interactivo de comandos' },
  { command: '/session', description: 'Cambiar de sesion o abrir una nueva' },
  { command: '/new', description: 'Iniciar una nueva conversacion limpia' },
  { command: '/sidebar', description: 'Mostrar u ocultar barra lateral de tokens/modelo' },
  { command: '/call', description: 'Abrir panel ASCII de llamada Live Audio' },
  { command: '/call-orquest', description: 'Elegir agentes y abrir panel ASCII de orquestacion' },
  { command: '/goal', description: 'Modo autonomo *goal (k pausa/reanuda, Esc detiene)', usage: '/goal <objetivo>' },
  { command: '/compact', description: 'Compactar el historial de la conversacion (*compacting)' },
  { command: '/export', description: 'Exportar conversacion actual a Markdown', usage: '/export [ruta]' },
  { command: '/diff', description: 'Ver ultimo diff de codigo generado en la sesion' },
  { command: '/copy', description: 'Copiar la ultima respuesta de HELIX al portapapeles' },
  { command: '/history', description: 'Ver resumen del historial de la sesion actual' },
  { command: '/image', description: 'Adjuntar una imagen al siguiente prompt', usage: '/image <ruta>' },
  { command: '/attach', description: 'Adjuntar un archivo de texto/codigo/PDF', usage: '/attach <ruta>' },
  { command: '/clear-attachments', description: 'Limpiar adjuntos pendientes' },
  { command: '/thoughts', description: 'Mostrar u ocultar pensamientos del agente', usage: '/thoughts [on|off]' },
  { command: '/routing', description: 'Ver o cambiar el motor de herramientas (v1|v2|shadow)', usage: '/routing [v1|v2|shadow]' },
  { command: '/exit', description: 'Salir del CLI' },
];

export class Autocompleter {
  private skills: string[] = [];
  private remoteSkills: string[] = [];
  private localSkills: string[] = [];
  private mcpTools: string[] = [];
  private readonly userSkillsDirectory: string;

  constructor(private client?: AgentClient, userSkillsDirectory = getUserSkillsDirectory()) {
    this.userSkillsDirectory = userSkillsDirectory;
    this.refreshLocalSkills();
  }

  private refreshLocalSkills(): void {
    this.localSkills = discoverUserSkillNames(this.userSkillsDirectory);
    const baseSkills = this.client ? this.remoteSkills : this.skills;
    this.skills = [...new Set([...baseSkills, ...this.localSkills])]
      .sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' }));
  }

  public async refreshSuggestions(): Promise<void> {
    if (!this.client || !this.client.connected) return;
    try {
      const skills = await this.client.getSkills();
      if (skills) {
        this.remoteSkills = skills.map((s) => s.name);
      }
    } catch {
      // Ignored if client is offline
    }

    try {
      const servers = await this.client.getMcpServers();
      if (servers) {
        const tools: string[] = [];
        for (const s of servers) {
          tools.push(s.name);
          if (s.tools) {
            for (const t of s.tools) {
              tools.push(`${s.name}_${t.name}`);
            }
          }
        }
        this.mcpTools = tools;
      }
    } catch {
      // Ignored
    }

    this.refreshLocalSkills();
  }

  public getSkills(): string[] {
    return this.skills;
  }

  public getMcpTools(): string[] {
    return this.mcpTools;
  }

  /**
   * Completer function matching readline specification:
   * (line: string) => [string[], string]
   */
  public completer(line: string): [string[], string] {
    // A skill may be created by another HELIX surface while the REPL is open.
    // Keep Tab completion current without exposing the skill file contents.
    this.refreshLocalSkills();
    const trimmed = line.trimStart();

    // 1. Skill sub-arguments for /skill <name>
    if (trimmed.startsWith('/skill ')) {
      const arg = trimmed.slice('/skill '.length).toLowerCase();
      const hits = this.skills
        .filter((s) => s.toLowerCase().startsWith(arg))
        .map((s) => `/skill ${s}`);
      return [hits.length ? hits : this.skills.map((s) => `/skill ${s}`), line];
    }

    // 2. Microphone sub-arguments
    if (trimmed.startsWith('/microphone ')) {
      const arg = trimmed.slice('/microphone '.length).toLowerCase();
      const options = ['/microphone enable', '/microphone disable'];
      const hits = options.filter((o) => o.toLowerCase().startsWith(trimmed.toLowerCase()));
      return [hits.length ? hits : options, line];
    }

    // 3. Model sub-arguments
    if (trimmed.startsWith('/model ')) {
      const options = ['/model list', '/model set ', '/model effort low', '/model effort medium', '/model effort high'];
      const hits = options.filter((o) => o.toLowerCase().startsWith(trimmed.toLowerCase()));
      return [hits.length ? hits : options, line];
    }

    // 3b. Memory sub-arguments
    if (trimmed.startsWith('/memory ')) {
      const options = ['/memory stats', '/memory rules', '/memory reset'];
      const hits = options.filter((o) => o.toLowerCase().startsWith(trimmed.toLowerCase()));
      return [hits.length ? hits : options, line];
    }

    // 4. Browser sub-arguments
    if (trimmed.startsWith('/browser ')) {
      const options = ['/browser open https://'];
      return [options, line];
    }

    // 4. Slash command autocompletion
    if (trimmed.startsWith('/')) {
      const hits = SLASH_COMMANDS
        .map((c) => c.command)
        .filter((c) => c.toLowerCase().startsWith(trimmed.toLowerCase()));
      return [hits.length ? hits : SLASH_COMMANDS.map((c) => c.command), line];
    }

    // 5. In-line @skill mention autocompletion
    const lastAtMatch = /(?:^|\s)(@)([a-zA-Z0-9_-]*)$/.exec(line);
    if (lastAtMatch) {
      const prefix = line.slice(0, line.length - lastAtMatch[2].length);
      const query = lastAtMatch[2].toLowerCase();
      const matches = this.skills.filter((s) => s.toLowerCase().startsWith(query));
      const hits = (matches.length ? matches : this.skills).map((s) => `${prefix}${s} `);
      return [hits, line];
    }

    // 6. In-line #mcp mention autocompletion
    const lastHashMatch = /(?:^|\s)(#)([a-zA-Z0-9_-]*)$/.exec(line);
    if (lastHashMatch) {
      const prefix = line.slice(0, line.length - lastHashMatch[2].length);
      const query = lastHashMatch[2].toLowerCase();
      const matches = this.mcpTools.filter((t) => t.toLowerCase().startsWith(query));
      const hits = (matches.length ? matches : this.mcpTools).map((t) => `${prefix}${t} `);
      return [hits, line];
    }

    return [[], line];
  }

  /**
   * Formats the list of commands for display.
   */
  public renderHelp(): void {
    console.log('');
    console.log(`  ${chalk.hex('#FF8C00').bold('⬡ Comandos Disponibles')}  ${chalk.gray('(/ + [Tab] para autocompletar)')}`);
    console.log(`  ${chalk.gray('─'.repeat(50))}`);
    for (const cmd of SLASH_COMMANDS) {
      const usage = cmd.usage ? `  ${chalk.gray(cmd.usage)}` : '';
      console.log(`  ${chalk.magenta(cmd.command.padEnd(16))} ${chalk.gray(cmd.description)}${usage}`);
    }

    console.log('');
    console.log(`  ${chalk.hex('#FF8C00').bold('⬡ Prefijos Especiales')}`);
    console.log(`  ${chalk.gray('─'.repeat(50))}`);
    console.log(`  ${formatSkill('nombre')}            ${chalk.gray('Invoca una skill registrada')}`);
    console.log(`  ${formatMcp('herramienta')}       ${chalk.gray('Invoca herramientas MCP')}`);
    console.log('');
  }
}
