import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

/**
 * A search result. Only title/url are required, so the plain web results the
 * endpoint has always returned still render. The extra fields are what the
 * search service sends for a video hit.
 */
export type DeckResult = {
  title: string;
  url: string;
  snippet: string;
  kind?: 'video' | 'page';
  video_id?: string;
  channel?: string;
  duration?: string;
  thumbnail?: string;
};

type DeckProps = {
  results: DeckResult[];
  /** Disables the grid while a new search is running. */
  busy?: boolean;
  /** Optional: pull the page text through JARVIS when a site refuses to be framed. */
  onReadPage?: (url: string) => void;
};

type Embed = { provider: 'youtube' | 'vimeo' | 'dailymotion' | 'file' | 'frame'; src: string };

type Card = {
  key: string;
  url: string;
  title: string;
  snippet: string;
  host: string;
  domain: string;
  site: string;
  kind: 'video' | 'page';
  thumb: string | null;
  embed: Embed | null;
  channel: string;
  duration: string;
};

/* Hosts that send X-Frame-Options / frame-ancestors and will always come back
   as an empty frame. We skip the frame entirely for these and show the panel. */
const FRAME_BLOCKERS = [
  /(^|\.)google\.[a-z.]+$/,
  /(^|\.)youtube\.com$/,
  /(^|\.)youtu\.be$/,
  /(^|\.)facebook\.com$/,
  /(^|\.)instagram\.com$/,
  /(^|\.)x\.com$/,
  /(^|\.)twitter\.com$/,
  /(^|\.)linkedin\.com$/,
  /(^|\.)reddit\.com$/,
  /(^|\.)github\.com$/,
  /(^|\.)amazon\.[a-z.]+$/,
  /(^|\.)netflix\.com$/,
  /(^|\.)whatsapp\.com$/,
  /(^|\.)tiktok\.com$/,
  /(^|\.)pinterest\.[a-z.]+$/,
  /(^|\.)stackoverflow\.com$/,
  /(^|\.)medium\.com$/,
  /(^|\.)bing\.com$/,
];

/* Hosts we will happily put in an iframe as a video player. */
const VIDEO_HOSTS = [
  /(^|\.)youtube\.com$/,
  /(^|\.)youtu\.be$/,
  /(^|\.)vimeo\.com$/,
  /(^|\.)dailymotion\.com$/,
  /(^|\.)twitch\.tv$/,
];

const VIDEO_FILE = /\.(mp4|webm|ogv|ogg)(\?|#|$)/i;

function parseUrl(raw: string): URL | null {
  try {
    const url = new URL(raw);
    return url.protocol === 'http:' || url.protocol === 'https:' ? url : null;
  } catch {
    return null;
  }
}

function youtubeId(url: URL): string | null {
  const host = url.hostname.replace(/^www\./, '');
  if (host === 'youtu.be') return url.pathname.split('/').filter(Boolean)[0] ?? null;
  if (!/youtube(-nocookie)?\.com$/.test(host)) return null;
  if (url.pathname === '/watch') return url.searchParams.get('v');
  const match = url.pathname.match(/^\/(embed|shorts|v|live)\/([\w-]{6,})/);
  return match ? match[2] : null;
}

function buildEmbed(url: URL): Embed | null {
  const host = url.hostname.replace(/^www\./, '');
  const yt = youtubeId(url);
  if (yt) return { provider: 'youtube', src: `https://www.youtube-nocookie.com/embed/${yt}?autoplay=1&rel=0` };
  if (/(^|\.)vimeo\.com$/.test(host)) {
    const id = url.pathname.match(/^\/(\d{5,})/);
    if (id) return { provider: 'vimeo', src: `https://player.vimeo.com/video/${id[1]}?autoplay=1` };
  }
  if (/(^|\.)dailymotion\.com$/.test(host)) {
    const id = url.pathname.match(/^\/video\/([a-z0-9]+)/i);
    if (id) return { provider: 'dailymotion', src: `https://geo.dailymotion.com/embed/video/${id[1]}?autoplay=1` };
  }
  if (VIDEO_FILE.test(url.pathname)) return { provider: 'file', src: url.href };
  if (VIDEO_HOSTS.some(pattern => pattern.test(host))) return { provider: 'frame', src: url.href };
  return null;
}

const GENERIC_LABELS = new Set(['co', 'com', 'org', 'net', 'gov', 'ac', 'edu', 'or', 'ne']);

function siteName(host: string): string {
  const labels = host.replace(/^www\./, '').split('.');
  let label = labels[0] ?? host;
  if (labels.length >= 3 && GENERIC_LABELS.has(labels[labels.length - 2])) label = labels[labels.length - 3];
  else if (labels.length >= 3) label = labels[labels.length - 2];
  return label.charAt(0).toUpperCase() + label.slice(1);
}

function toCard(result: DeckResult, index: number): Card | null {
  const url = parseUrl(result.url);
  if (!url) return null;
  let embed = buildEmbed(url);
  const declaredId = result.video_id?.trim();
  if (declaredId && embed?.provider !== 'youtube') {
    embed = { provider: 'youtube', src: `https://www.youtube-nocookie.com/embed/${declaredId}?autoplay=1&rel=0` };
  }
  // A result the service already marked as a video stays a video even when we
  // cannot build a player for it: it opens in a plain frame instead.
  if (result.kind === 'video' && !embed) embed = { provider: 'frame', src: url.href };
  const isVideo = result.kind === 'video' || embed !== null;
  const ytId = declaredId || (embed?.provider === 'youtube' ? youtubeId(url) : null);
  return {
    key: `${result.url}-${index}`,
    url: url.href,
    title: result.title?.trim() || url.hostname,
    snippet: result.snippet?.trim() ?? '',
    host: url.hostname,
    domain: url.hostname.replace(/^www\./, ''),
    site: siteName(url.hostname),
    kind: isVideo ? 'video' : 'page',
    thumb: result.thumbnail?.trim() || (ytId ? `https://i.ytimg.com/vi/${ytId}/hqdefault.jpg` : null),
    embed: isVideo ? embed : null,
    channel: result.channel?.trim() || '',
    duration: result.duration?.trim() || '',
  };
}

function framesBlocked(host: string): boolean {
  return FRAME_BLOCKERS.some(pattern => pattern.test(host));
}

function SiteMark({ card, size = 'small' }: { card: Card; size?: 'small' | 'large' }) {
  const [failed, setFailed] = useState(false);
  const className = size === 'large' ? 'deck-mark large' : 'deck-mark';
  if (failed) {
    return (
      <span className={`${className} letter`} aria-hidden="true">{card.site.slice(0, 1).toUpperCase()}</span>
    );
  }
  return (
    <img
      className={className}
      src={`https://www.google.com/s2/favicons?sz=64&domain=${encodeURIComponent(card.host)}`}
      alt=""
      loading="lazy"
      referrerPolicy="no-referrer"
      onError={() => setFailed(true)}
    />
  );
}

function VideoThumb({ card }: { card: Card }) {
  const [failed, setFailed] = useState(false);
  if (!card.thumb || failed) {
    return (
      <span className="deck-mark large letter" aria-hidden="true">{card.site.slice(0, 1).toUpperCase()}</span>
    );
  }
  return <img className="deck-thumb" src={card.thumb} alt="" loading="lazy" referrerPolicy="no-referrer" onError={() => setFailed(true)} />;
}

function Stage({ card, onReadPage }: { card: Card; onReadPage?: (url: string) => void }) {
  // A refused frame is indistinguishable from a loaded one in the DOM: both
  // report load and both hide their document. So known blockers get the panel
  // up front, and every other page keeps a visible way out instead of a guess.
  const [blocked, setBlocked] = useState(() => framesBlocked(card.host));
  const [loaded, setLoaded] = useState(false);
  const [notice, setNotice] = useState(true);

  useEffect(() => {
    setBlocked(framesBlocked(card.host));
    setLoaded(false);
    setNotice(true);
  }, [card.url, card.host]);

  useEffect(() => {
    if (blocked) return;
    const timer = window.setTimeout(() => setBlocked(true), 12000);
    return () => window.clearTimeout(timer);
  }, [blocked, card.url]);

  if (card.kind === 'video' && card.embed) {
    if (card.embed.provider === 'file') {
      return <video className="viewer-media" src={card.embed.src} controls autoPlay playsInline />;
    }
    return (
      <div className="viewer-video">
        <div className="viewer-video-frame">
        <iframe
          src={card.embed.src}
          title={card.title}
          width="1120"
          height="630"
          allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; fullscreen"
          allowFullScreen
          referrerPolicy="strict-origin-when-cross-origin"
        />
        </div>
      </div>
    );
  }

  if (blocked) {
    return (
      <div className="viewer-fallback">
        <SiteMark card={card} size="large" />
        <b dir="auto">{card.title}</b>
        <small>{card.domain}</small>
        <p>This site does not allow its pages to open inside another app, so there is nothing to show here.</p>
        <div className="viewer-fallback-actions">
          <a className="btn" href={card.url} target="_blank" rel="noreferrer">Open in browser</a>
          {onReadPage && <button type="button" className="btn secondary" onClick={() => onReadPage(card.url)}>Read text with JARVIS</button>}
          <button
            type="button"
            className="btn ghost"
            onClick={() => setBlocked(false)}
          >
            Try loading it anyway
          </button>
        </div>
      </div>
    );
  }

  return (
    <>
      <iframe
        className="viewer-media"
        src={card.url}
        title={card.title}
        sandbox="allow-scripts allow-same-origin allow-popups allow-forms"
        referrerPolicy="no-referrer"
        onLoad={() => setLoaded(true)}
      />
      {notice && loaded && (
        <div className="viewer-notice">
          <span>Blank or blocked?</span>
          <a href={card.url} target="_blank" rel="noreferrer">Open in browser</a>
          <button type="button" onClick={() => setBlocked(true)}>Show details</button>
          <button type="button" className="viewer-notice-x" aria-label="Dismiss" onClick={() => setNotice(false)}>✕</button>
        </div>
      )}
    </>
  );
}

function Viewer({ cards, index, onIndex, onClose, onReadPage }: {
  cards: Card[];
  index: number;
  onIndex: (next: number) => void;
  onClose: () => void;
  onReadPage?: (url: string) => void;
}) {
  const card = cards[index];
  const shell = useRef<HTMLDivElement | null>(null);
  const closeButton = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    closeButton.current?.focus();
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => { document.body.style.overflow = previous; };
  }, []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { event.preventDefault(); onClose(); return; }
      if (event.key !== 'Tab') return;
      const nodes = Array.from(shell.current?.querySelectorAll<HTMLElement>('a[href], button:not([disabled]), iframe, video, [tabindex]:not([tabindex="-1"])') ?? []);
      if (!nodes.length) return;
      const first = nodes[0];
      const last = nodes[nodes.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  if (!card) return null;
  const hasPrev = index > 0;
  const hasNext = index < cards.length - 1;

  return (
    <div className="viewer" role="dialog" aria-modal="true" aria-label={card.title} onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
      <div className="viewer-shell" ref={shell}>
        <header className="viewer-head">
          <span className={`deck-badge inline ${card.kind}`}>{card.kind === 'video' ? 'VIDEO' : 'PAGE'}</span>
          <div className="viewer-id">
            <span className="viewer-title" dir="auto">{card.title}</span>
            <span className="viewer-sub">
              <SiteMark card={card} />
              {card.kind === 'video' && card.channel ? `${card.channel} · ${card.domain}` : card.domain}
              {card.kind === 'video' && card.duration ? ` · ${card.duration}` : ''}
            </span>
          </div>
          <div className="viewer-actions">
            <button type="button" className="btn ghost tiny" aria-label="Previous result" disabled={!hasPrev} onClick={() => onIndex(index - 1)}>←</button>
            <span className="viewer-count">{index + 1} / {cards.length}</span>
            <button type="button" className="btn ghost tiny" aria-label="Next result" disabled={!hasNext} onClick={() => onIndex(index + 1)}>→</button>
            <a className="btn secondary tiny" href={card.url} target="_blank" rel="noreferrer">Open in browser</a>
            <button type="button" ref={closeButton} className="btn ghost tiny viewer-close" aria-label="Close" onClick={onClose}>✕</button>
          </div>
        </header>
        <div className="viewer-stage">
          <Stage card={card} onReadPage={onReadPage} />
        </div>
        <footer className="viewer-foot">
          <span className="viewer-url" dir="ltr">{card.url}</span>
          <span className="viewer-hint">Esc closes</span>
        </footer>
      </div>
    </div>
  );
}

/**
 * Search results as a grid of cards. Enter or click opens one full screen:
 * a video plays in the provider's embed, a page loads in a sandboxed frame,
 * and a site that refuses framing gets a panel instead of a blank rectangle.
 */
export default function ResultDeck({ results, busy = false, onReadPage }: DeckProps) {
  const cards = useMemo(() => results.map(toCard).filter((card): card is Card => card !== null), [results]);
  const [openIndex, setOpenIndex] = useState<number | null>(null);
  const grid = useRef<HTMLDivElement | null>(null);

  const close = useCallback(() => {
    setOpenIndex(current => {
      if (current !== null) {
        const node = grid.current?.querySelectorAll<HTMLButtonElement>('.deck-card')[current];
        window.setTimeout(() => node?.focus(), 0);
      }
      return null;
    });
  }, []);

  const onGridKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const nav = ['ArrowRight', 'ArrowLeft', 'ArrowUp', 'ArrowDown', 'Home', 'End'];
    if (!nav.includes(event.key)) return;
    const nodes = Array.from(grid.current?.querySelectorAll<HTMLButtonElement>('.deck-card') ?? []);
    if (!nodes.length) return;
    const current = nodes.indexOf(document.activeElement as HTMLButtonElement);
    const rtl = grid.current ? window.getComputedStyle(grid.current).direction === 'rtl' : false;
    let columns = 1;
    for (let i = 1; i < nodes.length; i += 1) {
      if (nodes[i].offsetTop !== nodes[0].offsetTop) break;
      columns = i + 1;
    }
    let next = current < 0 ? 0 : current;
    if (event.key === 'ArrowRight') next = current < 0 ? 0 : current + (rtl ? -1 : 1);
    else if (event.key === 'ArrowLeft') next = current < 0 ? 0 : current + (rtl ? 1 : -1);
    else if (event.key === 'ArrowDown') next = current < 0 ? 0 : current + columns;
    else if (event.key === 'ArrowUp') next = current < 0 ? 0 : current - columns;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = nodes.length - 1;
    next = Math.max(0, Math.min(nodes.length - 1, next));
    event.preventDefault();
    nodes[next].focus();
  };

  if (!cards.length) {
    return results.length ? <p className="fine">These results could not be shown. Try another search.</p> : null;
  }

  return (
    <>
      <div className="deck-head">
        <b>Results</b>
        <small>Click or press Enter to open · arrows to move</small>
      </div>
      <div className="deck" ref={grid} role="list" onKeyDown={onGridKeyDown} aria-busy={busy}>
        {cards.map((card, index) => (
          <button
            type="button"
            role="listitem"
            key={card.key}
            className={`deck-card ${card.kind}`}
            disabled={busy}
            aria-label={`${card.kind === 'video' ? 'Play' : 'Open'} ${card.title}`}
            onClick={() => setOpenIndex(index)}
          >
            <span className="deck-media">
              {card.kind === 'video'
                ? <VideoThumb card={card} />
                : <span className="deck-site"><SiteMark card={card} size="large" /><span className="deck-site-name">{card.site}</span></span>}
              {card.kind === 'video' && <span className="deck-play" aria-hidden="true"><i /></span>}
              {card.kind === 'video' && card.duration && <span className="deck-duration" dir="ltr">{card.duration}</span>}
              <span className={`deck-badge ${card.kind}`}>{card.kind === 'video' ? 'Video' : 'Page'}</span>
            </span>
            <span className="deck-body">
              <span className="deck-title" dir="auto">{card.title}</span>
              {card.snippet && <span className="deck-snippet" dir="auto">{card.snippet}</span>}
              <span className="deck-foot">
                {card.kind === 'video' && card.channel
                  ? <span className="deck-channel" dir="auto">{card.channel}</span>
                  : <span className="deck-domain" dir="ltr">{card.domain}</span>}
                <span className="deck-open" aria-hidden="true">{card.kind === 'video' ? 'Play' : 'Open'}</span>
              </span>
            </span>
          </button>
        ))}
      </div>
      {openIndex !== null && cards[openIndex] && createPortal(
        <Viewer
          cards={cards}
          index={openIndex}
          onIndex={setOpenIndex}
          onClose={close}
          onReadPage={onReadPage}
        />,
        document.body,
      )}
    </>
  );
}
