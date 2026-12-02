import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { test } from 'node:test'

const desktopRoot = path.resolve(__dirname, '..')
const read = (relativePath: string) =>
  readFileSync(path.join(desktopRoot, relativePath), 'utf8')

const ipcSource = read('electron/ipc.ts')
const preloadSource = read('electron/preload.ts')
const mainSource = read('electron/main.ts')
const graphSource = read(
  'renderer/src/components/OrchestrationGraph/OrchestrationGraph.tsx',
)
const layoutTestSource = read(
  'renderer/src/components/OrchestrationGraph/orchestrationLayout.test.ts',
)

const subagentChannels = [
  'helix:get-subagent-profiles',
  'helix:get-subagent-status',
  'helix:get-subagent-chat-history',
  'helix:get-subagent-groups',
  'helix:get-subagent-group-messages',
  'helix:create-subagent-group',
  'helix:send-subagent-group-message',
  'helix:get-subagent-routing-options',
  'helix:set-subagent-route',
  'helix:create-subagent-profile',
  'helix:update-subagent-profile',
  'helix:chat-subagent',
  'helix:get-subagent-memories',
  'helix:save-subagent-memory',
  'helix:update-subagent-memory',
  'helix:delete-subagent-memory',
]

const preloadMethods = [
  'getSubagentProfiles',
  'getSubagentStatus',
  'getSubagentRoutingOptions',
  'setSubagentRoute',
  'createSubagentProfile',
  'updateSubagentProfile',
  'getSubagentChatHistory',
  'getSubagentGroups',
  'getSubagentGroupMessages',
  'createSubagentGroup',
  'sendSubagentGroupMessage',
  'chatWithSubagent',
  'getSubagentMemories',
  'saveSubagentMemory',
  'updateSubagentMemory',
  'deleteSubagentMemory',
  'onSubagentDirectMessage',
]

test('every subagent IPC channel has a main-process handler', () => {
  for (const channel of subagentChannels) {
    assert.match(ipcSource, new RegExp(`ipcMain\\.handle\\('${channel}'`))
  }
})

test('preload exposes every subagent bridge method and channel', () => {
  for (const method of preloadMethods) {
    assert.match(preloadSource, new RegExp(`\\b${method}\\b`))
  }
  for (const channel of subagentChannels) {
    assert.match(preloadSource, new RegExp(`ipcRenderer\\.invoke\\(\\s*'${channel}'`))
  }
})

test('subagent direct messages are forwarded to the orchestration window', () => {
  assert.match(ipcSource, /'subagent_direct_message': 'helix:subagent_direct_message'/)
  assert.match(ipcSource, /this\.orchestrationWindow\.webContents\.send\(channel, data\)/)
  assert.match(preloadSource, /helix:subagent_direct_message/)
})

test('main process creates and auto-manages the orchestration window', () => {
  assert.match(mainSource, /#orchestration/)
  assert.match(mainSource, /setOrchestrationWindow\(orchestrationWindow\)/)
  assert.match(mainSource, /helix:toggle-orchestration-graph/)
  assert.match(mainSource, /helix:close-orchestration-graph/)
  assert.match(mainSource, /orchestrationAutoOpened/)
  assert.match(mainSource, /activeOrchestrationAgents/)
  assert.match(mainSource, /SUBAGENT_SPAWNED/)
  assert.match(mainSource, /AGENT_STARTED/)
})

test('orchestration graph subscribes to lifecycle events and has layout coverage', () => {
  for (const eventName of [
    'SUBAGENT_SPAWNED',
    'SUBAGENT_STATUS_CHANGED',
    'SUBAGENT_COMPLETED',
    'SUBAGENT_FAILED',
    'SUBAGENT_CANCELLED',
    'AGENT_STARTED',
    'AGENT_COMPLETED',
    'AGENT_FAILED',
    'AGENT_CANCELLED',
  ]) {
    assert.match(graphSource, new RegExp(`'${eventName}'`))
  }
  assert.match(graphSource, /useAgent\(\)/)
  assert.match(graphSource, /closeOrchestrationGraph\(\)/)
  assert.match(graphSource, /helix\.orchestration\.collapsed/)
  assert.match(graphSource, /helix\.orchestration\.layout/)
  assert.match(layoutTestSource, /calculateEdgeGeometry/)
  assert.match(layoutTestSource, /tree/)
})
