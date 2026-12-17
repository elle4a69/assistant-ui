import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const apiSource = await readFile(
  new URL('../src/api.ts', import.meta.url),
  'utf8',
);

const settingsViewSource = await readFile(
  new URL('../src/SettingsView.tsx', import.meta.url),
  'utf8',
);

const assistantViewSource = await readFile(
  new URL('../src/AppointmentAssistantView.tsx', import.meta.url),
  'utf8',
);

test('api.ts exposes userAssistantAiEnabled across settings, runtime config, workflow settings, and normalizer', () => {
  assert.match(
    apiSource,
    /export interface UserAppSettings \{[\s\S]*?userAssistantAiEnabled: boolean;/,
  );
  assert.match(
    apiSource,
    /export interface UserRuntimeConfig \{[\s\S]*?userAssistantAiEnabled: boolean;/,
  );
  assert.match(
    apiSource,
    /export interface AppointmentWorkflowSettings \{[\s\S]*?userAssistantAiEnabled: boolean;/,
  );
  assert.match(
    apiSource,
    /userAssistantAiEnabled:\s*raw\.userAssistantAiEnabled !== false/,
  );
});

test('SettingsView wires userAssistantAiEnabled state, load/save sync, and toggle switch', () => {
  assert.match(
    settingsViewSource,
    /const \[userAssistantAiEnabled, setUserAssistantAiEnabled\] = useState\(true\);/,
  );
  assert.match(
    settingsViewSource,
    /setUserAssistantAiEnabled\(emp\.userAssistantAiEnabled !== false\);/,
  );
  assert.match(
    settingsViewSource,
    /setUserAssistantAiEnabled\(saved\.userAssistantAiEnabled !== false\);/,
  );
  assert.match(
    settingsViewSource,
    /data-testid="settings-user-assistant-ai-enabled"/,
  );
  assert.match(settingsViewSource, /User Assistant AI Responses/);
  assert.match(
    settingsViewSource,
    /Allow the User App to receive AI replies on the Assistant page\. When off, the Assistant page stays visible but AI responses are disabled\./,
  );
});

test('AppointmentAssistantView disables user AI composer and follow-up actions when userAssistantAiEnabled is false', () => {
  assert.match(
    assistantViewSource,
    /const isUserAiDisabled = role === 'user' && settings\?\.userAssistantAiEnabled === false;/,
  );
  assert.match(
    assistantViewSource,
    /data-testid="user-assistant-ai-disabled-banner"/,
  );
  assert.match(
    assistantViewSource,
    /data-testid="user-assistant-ai-off-badge"/,
  );
  assert.match(assistantViewSource, /AI Off/);
  assert.match(
    assistantViewSource,
    /if \(!trimmed \|\| sending \|\| isUserAiDisabled\) return;/,
  );
  assert.match(
    assistantViewSource,
    /disabled=\{sending \|\| isUserAiDisabled\}/,
  );
  assert.match(
    assistantViewSource,
    /disabled=\{sending \|\| isUserAiDisabled \|\| !draft\.trim\(\)\}/,
  );
  assert.match(
    assistantViewSource,
    /const aiBlocked = isUserAiDisabled && option\.action === 'send_followup';/,
  );
  assert.match(
    assistantViewSource,
    /disabled=\{Boolean\(runningActionKey\) \|\| aiBlocked\}/,
  );
});
