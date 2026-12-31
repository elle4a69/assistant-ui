import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const protocolSource = await readFile(new URL('../src/agentConsoleProtocol.ts', import.meta.url), 'utf8');
const transpiled = ts.transpileModule(protocolSource, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020 },
}).outputText;
const protocol = await import(`data:text/javascript;base64,${Buffer.from(transpiled).toString('base64')}`);
const viewSource = await readFile(new URL('../src/AgentConsole.tsx', import.meta.url), 'utf8');
const chatSource = await readFile(new URL('../src/OperationsAIChat.tsx', import.meta.url), 'utf8');
const taskCenterSource = await readFile(new URL('../src/OperationsTaskCenter.tsx', import.meta.url), 'utf8');
const ticketsSource = await readFile(new URL('../src/SupportTicketsPanel.tsx', import.meta.url), 'utf8');
const apiSource = await readFile(new URL('../src/api.ts', import.meta.url), 'utf8');
const appSource = await readFile(new URL('../src/App.tsx', import.meta.url), 'utf8');
const viteSource = await readFile(new URL('../vite.config.ts', import.meta.url), 'utf8');

test('production websocket URL is same-origin and never exposes Fly port 8080', () => {
  assert.equal(
    protocol.buildAgentWebSocketUrl({ protocol: 'https:', host: 'tori.passistant.biz' }),
    'wss://tori.passistant.biz/ws/agent',
  );
  assert.equal(
    protocol.buildAgentWebSocketUrl({ protocol: 'http:', host: 'localhost:5190' }),
    'ws://localhost:5190/ws/agent',
  );
  assert.doesNotMatch(protocolSource + viewSource, /hostname}:8080|fly\.dev:8080/);
  assert.match(viteSource, /['"]\/ws['"]/);
  assert.match(viteSource, /ws:\s*true/);
});

test('protocol rejects malformed or unsequenced persisted frames', () => {
  assert.equal(protocol.parseAgentConsoleFrame('not json'), null);
  assert.equal(protocol.parseAgentConsoleFrame(JSON.stringify({ type: 'unknown' })), null);
  assert.equal(protocol.parseAgentConsoleFrame(JSON.stringify({
    type: 'status', runId: 'run-one', message: 'Working',
  })), null);

  assert.deepEqual(protocol.parseAgentConsoleFrame(JSON.stringify({
    type: 'status', runId: 'run-one', sequence: 2, step: 1, message: 'Working',
  })), {
    type: 'status', runId: 'run-one', sequence: 2, step: 1, message: 'Working',
  });
});

test('terminal state transitions are explicit and cancellation is not overwritten by progress', () => {
  assert.equal(protocol.nextAgentConsoleState('connecting', {
    type: 'run_started', runId: 'run-one', sequence: 1,
  }), 'running');
  assert.equal(protocol.nextAgentConsoleState('cancelling', {
    type: 'status', runId: 'run-one', sequence: 2,
  }), 'cancelling');
  assert.equal(protocol.nextAgentConsoleState('disconnected', {
    type: 'status', runId: 'run-one', sequence: 2, status: 'cancelling',
  }), 'cancelling');
  assert.equal(protocol.nextAgentConsoleState('running', {
    type: 'completed', runId: 'run-one', sequence: 3,
  }), 'completed');
  assert.equal(protocol.nextAgentConsoleState('running', {
    type: 'limit_reached', runId: 'run-one', sequence: 3,
  }), 'step_limit');
});

test('transport ready does not reset reconnect backoff before the run is acknowledged', () => {
  assert.equal(protocol.isRunAcknowledgementFrame({ type: 'ready' }), false);
  assert.equal(protocol.isRunAcknowledgementFrame({
    type: 'run_started', runId: 'run-one', sequence: 1,
  }), true);
  assert.match(viewSource, /isRunAcknowledgementFrame\(frame\).*reconnectAttemptRef\.current = 0/);
});

test('cancellation remains pending across disconnect and is resent after attach', () => {
  assert.equal(protocol.reconnectingAgentConsoleState(true), 'cancelling');
  assert.equal(protocol.reconnectingAgentConsoleState(false), 'disconnected');
  assert.equal(protocol.shouldResendAgentCancellation('attach', true, 'run-one'), true);
  assert.equal(protocol.shouldResendAgentCancellation('attach', false, 'run-one'), false);
  assert.equal(protocol.shouldResendAgentCancellation('start', true, 'run-one'), false);
});

test('terminal chunks strip dangerous controls before xterm rendering', () => {
  const cleaned = protocol.sanitizeTerminalChunk('safe\u0000\u001b]52;c;copy\u0007\u009b31mend');
  assert.equal(cleaned.includes('\u0000'), false);
  assert.equal(cleaned.includes('\u001b'), false);
  assert.equal(cleaned.includes('\u009b'), false);
});

test('structured terminal results are rendered as readable text instead of raw JSON', () => {
  const formatted = protocol.formatAgentTerminalMessage(
    '$ ops inspect_system_status\n'
      + '{"status":"ok","service":"assistant-ui","checks":[{"name":"database","healthy":true}],"warnings":[]}',
  );

  assert.equal(formatted, [
    'Result: Inspect system status',
    'Status: ok',
    'Service: assistant-ui',
    'Checks:',
    '  1.',
    '    Name: database',
    '    Healthy: Yes',
    'Warnings:',
    '  None',
  ].join('\n'));
  assert.doesNotMatch(formatted, /[{}"]|"status"/);
  assert.equal(
    protocol.formatAgentTerminalMessage('$ read main:notes.txt\nplain text output'),
    '$ read main:notes.txt\nplain text output',
  );
});

test('Agent Runner is monitor-only, responsive and cleans up browser resources', () => {
  assert.match(viewSource, /from '@xterm\/xterm'/);
  assert.match(viewSource, /from '@xterm\/addon-fit'/);
  assert.match(viewSource, /disableStdin:\s*true/);
  assert.match(viewSource, /new ResizeObserver/);
  assert.match(viewSource, /observer\.disconnect\(\)/);
  assert.match(viewSource, /terminal\.dispose\(\)/);
  assert.match(viewSource, /socketRef\.current\?\.close\(\)/);
  assert.match(viewSource, /socketRef\.current !== socket/);
  assert.match(viewSource, /connectSocket\('start'/);
  assert.match(viewSource, /reconnectAttemptRef\.current >= 4/);
  assert.match(viewSource, /cancelRequestedRef\.current = true/);
  assert.match(viewSource, /shouldResendAgentCancellation\(mode, cancelRequestedRef\.current/);
  assert.match(viewSource, /formatAgentTerminalMessage\(frame\.message\)/);
  assert.match(viewSource, /socket\.send\(JSON\.stringify\(\{ type: 'cancel', runId: options\.runId \}\)\)/);
  assert.match(viewSource, /type:\s*'cancel'/);
  assert.match(viewSource, /sessionStorage/);
  assert.match(appSource, /\/agent-console/);
  assert.match(appSource, /Coding Agent/);
});

test('Agent Runner presents one persistent conversational coding-agent thread', () => {
  assert.match(viewSource, /getOperationsChatMessages/);
  assert.match(viewSource, /OperationsChatMessage/);
  assert.match(viewSource, /data-testid="agent-conversation-transcript"/);
  assert.match(viewSource, /message\.role === 'user'/);
  assert.match(viewSource, /event\.key === 'Enter' && !event\.shiftKey/);
  assert.match(viewSource, /<Send[^>]*\/>\s*}\s*\n\s*Send/);
  assert.match(viewSource, /Still not working/);
  assert.match(viewSource, /Voice turns are saved into this same conversation/);
  assert.doesNotMatch(viewSource, /One objective/);
  assert.doesNotMatch(viewSource, />\s*Start run\s*</);
});

test('OperationsTaskCenter and api.ts expose coding task lifecycle, durable notifications and release confirmation', () => {
  for (const fnName of [
    'listCodingTasks',
    'createCodingTask',
    'proposeCodingTaskRelease',
    'approveCodingTaskDeployment',
    'requeueCodingTask',
    'listOperationsNotifications',
    'markOperationsNotificationRead',
    'markAllOperationsNotificationsRead',
  ]) {
    assert.match(apiSource, new RegExp(`export async function ${fnName}\\b`));
  }
  assert.match(apiSource, /preApprovedForImplementation\?: boolean/);
  assert.match(apiSource, /turboMode\?: boolean/);
  assert.match(apiSource, /export interface CodingTask\b/);
  assert.match(apiSource, /export interface OperationsNotification\b/);

  assert.match(taskCenterSource, /data-testid="operations-notification-centre"/);
  assert.match(taskCenterSource, /data-testid="coding-task-requeue-btn"/);
  assert.match(taskCenterSource, /data-testid="coding-task-propose-release-btn"/);
  assert.match(taskCenterSource, /data-testid="coding-task-deploy-modal"/);
  assert.match(taskCenterSource, /data-testid="coding-task-deploy-input"/);
  assert.match(taskCenterSource, /data-testid="coding-task-deploy-confirm"/);
  assert.match(taskCenterSource, /document\.visibilityState === 'visible'/);
  assert.match(taskCenterSource, /5000/);
  assert.match(taskCenterSource, /onTasksChanged\?: \(\) => void/);
  assert.match(taskCenterSource, /task\.turboMode/);

  assert.match(chatSource, /<OperationsTaskCenter\b/);
  assert.match(chatSource, /data-testid="pre-approved-implementation-toggle"/);
  assert.match(chatSource, /data-testid="turbo-mode-toggle"/);
  assert.match(chatSource, /preApprovedForImplementation/);
  assert.match(chatSource, /onTasksChanged=\{\(\) => void loadMessages\(true\)\}/);

  assert.match(viewSource, /<OperationsTaskCenter\b/);
  assert.match(viewSource, /data-testid="pre-approved-implementation-toggle"/);
  assert.match(viewSource, /data-testid="turbo-mode-toggle"/);
  assert.match(viewSource, /createCodingTask/);
  assert.match(viewSource, /onTasksChanged=\{\(\) => void refreshConversation\(false\)\}/);
});

test('authorised coding-agent UI lists tickets and opens complete safe details', () => {
  assert.match(viewSource, /<SupportTicketsPanel\s*\/>/);
  assert.match(ticketsSource, /data-testid="support-tickets-panel"/);
  assert.match(ticketsSource, /getSupportTickets/);
  assert.match(ticketsSource, /getSupportTicket\(ticket\.id\)/);
  assert.match(ticketsSource, /data-testid="support-ticket-detail"/);
  for (const label of ['Observed behavior', 'Desired outcome', 'User impact', 'Evidence', 'Affected area', 'Source', 'Ticket reference', 'Coding task', 'Deployment action', 'Deployment state', 'Resolution', 'Created', 'Last updated']) {
    assert.match(ticketsSource, new RegExp(label));
  }
  assert.match(ticketsSource, /Not recorded/);
  assert.match(apiSource, /export interface SupportTicketDetail/);
  assert.match(apiSource, /export async function getSupportTicket\b/);
});
