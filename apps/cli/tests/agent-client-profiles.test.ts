import test from 'node:test';
import assert from 'node:assert/strict';
import { AgentClient } from '../src/client/agent-client';

function clientRespondingWith(response: unknown): AgentClient {
  const client = new AgentClient({ wsToken: 'test-token', autoReconnect: false });
  (client as any).request = async (type: string, payload: unknown) => {
    assert.equal(type, 'GET_SUBAGENT_PROFILES');
    assert.deepEqual(payload, {});
    return response;
  };
  return client;
}

test('getSubagentProfiles accepts a direct array response', async () => {
  const profiles = [{ profile_id: 'flowbot', name: 'Flowbot' }];
  assert.deepEqual(await clientRespondingWith(profiles).getSubagentProfiles(), profiles);
});

test('getSubagentProfiles accepts an items-wrapped response', async () => {
  const profiles = [{ profile_id: 'eliot', name: 'Eliot' }];
  assert.deepEqual(
    await clientRespondingWith({ items: profiles }).getSubagentProfiles(),
    profiles,
  );
});

test('getSubagentProfiles returns an empty array for unexpected responses', async () => {
  assert.deepEqual(await clientRespondingWith(undefined).getSubagentProfiles(), []);
  assert.deepEqual(
    await clientRespondingWith({ items: 'not-an-array' }).getSubagentProfiles(),
    [],
  );
});
