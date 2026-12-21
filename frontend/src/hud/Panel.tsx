import type { CSSProperties, ReactNode } from 'react';

type PanelProps = {
  /** Small uppercase label above the title, e.g. "SCREEN AWARENESS". */
  eyebrow: string;
  title: string;
  /** Optional right-hand status tag, e.g. "READ ONLY". */
  tag?: string;
  tagTone?: 'ok' | 'warn' | 'alert';
  /** Stagger index for the boot-in animation. */
  index?: number;
  className?: string;
  /** Renders the header as a button that folds the body away. */
  collapsible?: boolean;
  open?: boolean;
  onToggle?: () => void;
  /** One line of live state shown in place of the body while folded. */
  summary?: string;
  children: ReactNode;
};

/**
 * Shared HUD frame: hairline border, cut corners, four corner brackets and a
 * header row. Panels are the secondary surface now, so most of them fold down
 * to a single header line with a live summary.
 */
export default function Panel({ eyebrow, title, tag, tagTone = 'ok', index = 0, className, collapsible, open = true, onToggle, summary, children }: PanelProps) {
  const heading = (
    <>
      <div className="panel-heading">
        <span className="eyebrow">{eyebrow}</span>
        <h2>{title}</h2>
      </div>
      <div className="panel-head-right">
        {tag && <span className={`panel-tag tag-${tagTone}`}>{tag}</span>}
        {collapsible && <span className={`chevron${open ? ' open' : ''}`} aria-hidden="true" />}
      </div>
    </>
  );

  return (
    <section
      className={`panel${collapsible ? ' foldable' : ''}${className ? ' ' + className : ''}`}
      style={{ '--boot-delay': `${140 + index * 110}ms` } as CSSProperties}
    >
      <span className="panel-bracket tl" aria-hidden="true" />
      <span className="panel-bracket tr" aria-hidden="true" />
      <span className="panel-bracket bl" aria-hidden="true" />
      <span className="panel-bracket br" aria-hidden="true" />
      {collapsible ? (
        <button type="button" className="panel-head as-button" onClick={onToggle} aria-expanded={open}>
          {heading}
        </button>
      ) : (
        <header className="panel-head">{heading}</header>
      )}
      {collapsible && !open && summary && <p className="panel-summary">{summary}</p>}
      <div className="panel-body" hidden={collapsible && !open}>{children}</div>
    </section>
  );
}
