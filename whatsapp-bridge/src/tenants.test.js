import test from 'node:test';
import assert from 'node:assert/strict';
import { loadTenantConfigs } from './tenants.js';

test('example tenant IDs fail locally instead of sending backend 400 requests', () => {
  assert.throws(() => loadTenantConfigs({ BIZXUS_TENANT_ID: 'PASTE_TENANT_ID_FROM_DASHBOARD',
    BIZXUS_WHATSAPP_BRIDGE_TOKEN: 'example-token' }), /invalid tenantId/);
});

test('discovery-only configuration needs no pinned placeholder session', () => {
  assert.deepEqual(loadTenantConfigs({}, { allowEmpty: true }), []);
});

test('valid pinned businesses retain their credentials and separate auth paths', () => {
  const id = '0123456789abcdef01234567';
  const [tenant] = loadTenantConfigs({ BIZXUS_TENANT_ID: id, BIZXUS_WHATSAPP_BRIDGE_TOKEN: 'synthetic-test-token' });
  assert.equal(tenant.tenantId, id);
  assert.equal(tenant.bridgeToken, 'synthetic-test-token');
  assert.ok(tenant.authPath.includes(id));
});
