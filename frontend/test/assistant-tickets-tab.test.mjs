import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, '..');

test('AppointmentAssistantView adds Tickets tab with URL sync and read-only user view', () => {
  const source = fs.readFileSync(
    path.join(frontendRoot, 'src', 'AppointmentAssistantView.tsx'),
    'utf8',
  );

  assert.match(source, /data-testid="assistant-tab-tickets"/);
  assert.match(source, /tab === 'tickets'/);
  assert.match(source, /setActiveTab\('chat'\)/);
  assert.match(source, /<SupportTicketsPanel\s*\/>/);
  assert.match(source, /getUserSupportTickets\(/);

  const userPanelStart = source.indexOf('data-testid="user-support-tickets-panel"');
  assert.notEqual(userPanelStart, -1, 'Missing user-support-tickets-panel');
  const userPanelEnd = source.indexOf("activeTab === 'questions'", userPanelStart);
  assert.notEqual(userPanelEnd, -1, 'Missing end of tickets panel section');
  const userPanel = source.slice(userPanelStart, userPanelEnd);

  assert.doesNotMatch(userPanel, /approveSupportTicketDeployment|Approve deployment|Rocket/);
  assert.doesNotMatch(userPanel, /codingTaskId|deploymentActionId|deploymentState/);
  assert.match(userPanel, /user-support-tickets-error/);
  assert.match(userPanel, /Retry/);
});

test('SettingsView no longer mounts OperationsAIChat / Business Assistant while keeping component file', () => {
  const settingsSource = fs.readFileSync(
    path.join(frontendRoot, 'src', 'SettingsView.tsx'),
    'utf8',
  );

  assert.doesNotMatch(settingsSource, /OperationsAIChat/);
  assert.doesNotMatch(settingsSource, /<h2>Business Assistant<\/h2>/);
  assert.equal(
    fs.existsSync(path.join(frontendRoot, 'src', 'OperationsAIChat.tsx')),
    true,
    'OperationsAIChat.tsx should stay on disk for existing tests',
  );
});
