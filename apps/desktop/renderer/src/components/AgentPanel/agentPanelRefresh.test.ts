import assert from 'node:assert/strict'
import Module from 'node:module'
import test from 'node:test'
import type { AgentLifecycleEvent } from '../../types/global'

type SnapshotApi = Parameters<typeof import('./AgentPanel').fetchAgentPanelSnapshot>[0]
type Profile = Awaited<ReturnType<SnapshotApi['getSubagentProfiles']>>[number]
type Group = Awaited<ReturnType<SnapshotApi['getSubagentGroups']>>[number]
type Load = (request: string, parent: unknown, isMain: boolean) => unknown
const moduleRef = Module as unknown as { _load: Load }
const originalLoad = moduleRef._load

function nullComponent() {
  return null
}

// AgentPanel.tsx is a React component with CSS and ESM-only renderer imports;
// this harness only needs the pure snapshot helper, so stub those imports.
const stubs: Record<string, unknown> = {
  'react-markdown': { __esModule: true, default: nullComponent },
  'remark-gfm': { __esModule: true, default: () => nullComponent },
  'rehype-highlight': { __esModule: true, default: () => nullComponent },
  '@blobatar/react': { Blobatar: nullComponent },
  blobatar: { blobatar: () => '', _layout: () => ({ palette: { head: '#000000' } }) },
  './SubagentAvatar': { SubagentAvatar: nullComponent, getSubagentColor: () => '#000000' },
  '../FloatingUI/MessageBubble': { CodeBlockCard: nullComponent, extractRawText: () => '' },
  '../FloatingUI/QuestionCard': { __esModule: true, default: nullComponent },
  './AgentPanel.css': {},
  '../FloatingUI/MessageBubble.css': {},
}

function loadSnapshotHelper(): typeof import('./AgentPanel').fetchAgentPanelSnapshot {
  moduleRef._load = function (request, parent, isMain) {
    if (Object.prototype.hasOwnProperty.call(stubs, request)) return stubs[request]
    return originalLoad.call(this, request, parent, isMain)
  }
  try {
    const loaded = require('./AgentPanel.tsx') as {
      fetchAgentPanelSnapshot: typeof import('./AgentPanel').fetchAgentPanelSnapshot
    }
    return loaded.fetchAgentPanelSnapshot
  } finally {
    moduleRef._load = originalLoad
  }
}

function profile(id: string, name: string): Profile {
  return { profile_id: id, name } as Profile
}

function group(id: string): Group {
  return { group_id: id, name: 'Test group', members: [], created_at: '' }
}

function status(profileId: string): AgentLifecycleEvent {
  return { profile_id: profileId, status: 'idle' } as AgentLifecycleEvent
}

function makeApi(overrides: Partial<SnapshotApi> = {}): SnapshotApi {
  return {
    getSubagentStatus: async () => [],
    getSubagentProfiles: overrides.getSubagentProfiles ?? (async () => [
      profile('researcher', 'Researcher'),
      profile('reviewer', 'Reviewer'),
    ]),
    getSubagentRoutingOptions: overrides.getSubagentRoutingOptions ?? (async () => ({
      providers: [], models: [],
    })),
    getSubagentGroups: overrides.getSubagentGroups ?? (async () => [group('group-1')]),
  }
}

test('failing status request keeps profiles, groups and routing options', async () => {
  const fetchSnapshot = loadSnapshotHelper()
  const statusError = new Error('status IPC unavailable')
  const calls: string[] = []
  const api = makeApi({
    getSubagentProfiles: async () => {
      calls.push('profiles')
      return [profile('researcher', 'Researcher')]
    },
  })

  const snapshot = await fetchSnapshot(
    api,
    Promise.reject(statusError),
    true,
    true,
  )

  assert.deepEqual(calls, ['profiles'])
  assert.deepEqual(snapshot.profiles, [profile('researcher', 'Researcher')])
  assert.equal(snapshot.statuses, null)
  assert.deepEqual(snapshot.routingOptions, { providers: [], models: [] })
  assert.deepEqual(snapshot.groups, [group('group-1')])
  assert.deepEqual(snapshot.errors, [statusError])
})

test('failing routing request keeps profiles and statuses', async () => {
  const fetchSnapshot = loadSnapshotHelper()
  const routingError = new Error('routing IPC unavailable')
  const api = makeApi({
    getSubagentRoutingOptions: async () => {
      throw routingError
    },
  })

  const snapshot = await fetchSnapshot(
    api,
    Promise.resolve([status('researcher')]),
    true,
    true,
  )

  assert.equal(snapshot.profiles?.length, 2)
  assert.deepEqual(snapshot.statuses, [status('researcher')])
  assert.equal(snapshot.routingOptions, null)
  assert.deepEqual(snapshot.groups, [group('group-1')])
  assert.deepEqual(snapshot.errors, [routingError])
})

test('failing profiles request clears only the profiles', async () => {
  const fetchSnapshot = loadSnapshotHelper()
  const profilesError = new Error('profiles IPC unavailable')
  const api = makeApi({
    getSubagentProfiles: async () => {
      throw profilesError
    },
  })

  const snapshot = await fetchSnapshot(
    api,
    Promise.resolve([status('researcher')]),
    false,
    true,
  )

  assert.deepEqual(snapshot.profiles, [])
  assert.deepEqual(snapshot.statuses, [status('researcher')])
  assert.deepEqual(snapshot.errors, [profilesError])
})

test('background refresh does not request profiles or routing options', async () => {
  const fetchSnapshot = loadSnapshotHelper()
  const calls: string[] = []
  const api = makeApi({
    getSubagentProfiles: async () => {
      calls.push('profiles')
      return []
    },
    getSubagentRoutingOptions: async () => {
      calls.push('routing')
      return { providers: [], models: [] }
    },
  })

  const snapshot = await fetchSnapshot(api, Promise.resolve([]), false, false)

  assert.deepEqual(calls, [])
  assert.equal(snapshot.profiles, null)
  assert.equal(snapshot.routingOptions, null)
  assert.deepEqual(snapshot.groups, [group('group-1')])
  assert.deepEqual(snapshot.errors, [])
})
