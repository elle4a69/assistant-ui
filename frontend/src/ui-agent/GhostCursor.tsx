import { MousePointer2 } from 'lucide-react';
import { useAgent, type CursorState, type HighlightState } from './AgentProvider';

export function GhostCursor({
  cursor: cursorProp,
  highlight: highlightProp,
}: {
  cursor?: CursorState;
  highlight?: HighlightState | null;
} = {}) {
  const agent = useAgent();
  const cursor = cursorProp ?? agent.cursor;
  const highlight = highlightProp !== undefined ? highlightProp : agent.highlight;

  return (
    <div data-agent-ignore="true" className="pointer-events-none fixed inset-0 z-[9999]">
      {highlight && (
        <div
          data-testid="agent-highlight"
          className="agent-highlight"
          style={{
            left: `${highlight.x - 4}px`,
            top: `${highlight.y - 4}px`,
            width: `${highlight.w + 8}px`,
            height: `${highlight.h + 8}px`,
          }}
        >
          {highlight.label && (
            <span className="agent-highlight-tag">Guide · {highlight.label}</span>
          )}
        </div>
      )}

      {cursor.visible && (
        <div
          data-testid="agent-ghost-cursor"
          className="agent-ghost-cursor"
          style={{
            transform: `translate3d(${cursor.x}px, ${cursor.y}px, 0)`,
          }}
        >
          <span
            className={`agent-cursor-glow ${cursor.pulse ? 'agent-cursor-pulse' : ''}`}
          />
          <MousePointer2 className="relative h-6 w-6 fill-sky-400 text-sky-100 drop-shadow-[0_0_8px_rgba(56,189,248,0.9)]" />
        </div>
      )}
    </div>
  );
}
