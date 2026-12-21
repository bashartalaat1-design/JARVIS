import type { CSSProperties, ReactNode } from 'react';

export type SignalKind = 'confirm' | 'danger' | 'plan' | 'result';

const KIND_LABEL: Record<SignalKind, string> = {
  confirm: 'CONFIRMATION',
  danger: 'DESTRUCTIVE · NAME REQUIRED',
  plan: 'PLAN',
  result: 'RESULT',
};

/**
 * A card that flies out from the core: what JARVIS understood, what it did, or
 * what it needs approved. `index` staggers the entrance so several cards arrive
 * one after another instead of all at once.
 */
export default function SignalCard({ kind, title, index = 0, children }: { kind: SignalKind; title: string; index?: number; children?: ReactNode }) {
  return (
    <article className={`signal signal-${kind}`} style={{ '--fly-delay': `${index * 110}ms` } as CSSProperties}>
      <span className="signal-kind">{KIND_LABEL[kind]}</span>
      <strong className="signal-title">{title}</strong>
      {children}
    </article>
  );
}
