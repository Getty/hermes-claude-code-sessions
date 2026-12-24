// Claude Code Sessions: one page in Hermes Desktop and the Webapp with every Claude Code session on every
// registered host (cards k106, k141, k142; docs/architecture.md 6.9 and 6.11; SDK at the pin:
// docs/hermes-interfaces.md 8f.6), a column beside the chat with those that wait and those that work, and their
// number in the status bar (card k159; 8f.9).
//
// Loaded uncompiled by Desktop's plugin loader: imports only '@hermes/plugin-sdk', 'react' and
// 'react/jsx-runtime', no JSX syntax. Looks come from Hermes: SDK components, Tailwind classes that Hermes
// itself ships (a class it does not use is not in its CSS and does nothing) and, for the rest, inline styles
// on its theme variables. `--portal-*` exist only in the redesigned shell, so each has a fallback.
//
// Data (createFeed). Nothing runs until something is on screen: `register` only adds the parts. Page, column and
// status bar item share one feed: it opens `ctx.socket('/events')` (the backend pushes the whole overview once,
// then on every change, and repeats the latest one after 10 s without a frame) and asks `ctx.rest('/overview')`
// at once and then on a 15 s tick whenever no frame came in the last 30 s, because a socket is a no-op on an OAuth
// remote and can drop for good. The last one to leave lets go of the socket and every timer. The column and the
// status bar item are there all day: without the page the feed asks with `?view=standby`, and the backend then
// asks the hosts less often while nothing changes.
//
// Overview (OverviewPage): per host a section with a grid of tiles, one button per session, sorted by what
// needs the reader first; a filter All / Needs you / Working.
//
// One session (SessionPage): the conversation from `ctx.rest('/transcript?…')`, its last 10 messages first and
// more on "Show older messages"; then only what came after the mark of the last good answer, every 5 s
// while the session works and at once when a frame shows it changed; one question at a time. An uninterrupted
// run of tool calls is one row. Below it the open permission requests of a session this Hermes started,
// or, for a followed or foreign session that waits (k110), the command that opens it in a terminal; then the
// message box.
//
// Nothing is posted without a click. Stop and Allow go through the UI kit's ConfirmDialog and only its yes
// posts, with `confirm: true`; a question of the session (AskUserQuestion) is answered, never allowed (k55);
// followed and foreign sessions get no answer controls, their requests stay with their starter (k46).
//
// The column (Column): the sessions that wait for an approval or an answer, with the same Allow and Deny as in the
// session view for those this Hermes started, then the working ones. A click opens a session on the page. It never
// opens itself. Its own X hides it, which is remembered; the status bar item and the command palette bring it back.
// The app's Close is switched off for it (`uncloseable`), since on a plugin's only pane that switches the whole
// plugin off (Hermes v1.0.7, components/pane-shell/tree/store.ts:981-1005).
//
// Everything a session or a host reports (name, folder, state, errors, the transcript, a reply, a permission
// request) is content, not markup: React text children or plain string props only, never HTML, Markdown, a
// link or an image.
// Every name here must be in the oldest supported Desktop too (v0.23.6): one that is missing keeps the whole file from
// loading. Newer members of `host` are looked up when they are used, area ids that need not be there are literals.
import {
  Badge,
  Button,
  Codicon,
  ConfirmDialog,
  DisclosureCaret,
  EmptyState,
  ErrorState,
  Loader,
  LogView,
  PanelHeader,
  ROUTES_AREA,
  RowButton,
  SIDEBAR_NAV_AREA,
  SegmentedControl,
  Skeleton,
  StatusDot,
  Textarea,
  Tip,
  host as app
} from '@hermes/plugin-sdk'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

// The plugin id, the manifest name Hermes keys the plugin on (k129; plugin.yaml, dashboard/manifest.json,
// hermes_host.PLUGIN_ID): Desktop's ctx.rest builds /api/plugins/<id>/ from it and keys the opt-in on it
// (pinned Hermes apps/desktop/src/api/plugins.ts:115, plugins-store.ts:49,76-80).
const ID = 'claude-code-sessions'
const PATH = '/claude-sessions'
const NAME = 'Claude Code Sessions' // the page's name too, until the setting `page_title` gives another
const ICON = 'server-process'
const COLUMN = 'column' // the pane's id; Hermes puts the plugin's before it
const HIDDEN_KEY = 'columnHidden' // in ctx.storage: the reader has hidden the column
const TITLE_KEY = 'title' // in ctx.storage: the page's name as last answered
const POLL_MS = 15000 // the fallback's tick
const QUIET_MS = 30000 // no frame for longer than this: the socket is gone, the fallback asks
const AGE_TICK_MS = 30000 // the ages move on between frames, which come only on a change
const READ_MS = 5000 // an open conversation of a working session is read on this often
// A send waits for the reply up to 300 s in the backend (tools.REPLY_WAIT_CAP_S) after starting the messenger;
// Desktop's own request timeout (30 s) would give up first.
const SEND_TIMEOUT_MS = 360000
const ASK_TOOL = 'AskUserQuestion' // a question of the session: answered, never allowed (k55)
const PLAN_TOOL = 'ExitPlanMode' // a plan to approve

// `waitingFor` of a blocked session as Claude Code words it, recorded live with Claude Code 2.1.355 (k142);
// any other text is shown as "Waiting".
const WAITS_FOR_APPROVAL = ['permission prompt'] // a permission prompt, and a plan to approve (ExitPlanMode)
const WAITS_FOR_ANSWER = ['input needed'] // AskUserQuestion

// The numbers of messages "Show older messages" asks for after the first read (the backend's
// transcript.FIRST_MESSAGES; the last step is its LAST_MESSAGES).
const FIRST_MESSAGES = 10
const OLDER_STEPS = [30, 50, 70, 90, 100]
// Reading along keeps at most this many entries in the view, the newest.
const KEEP_ENTRIES = 300
// A reader this close to the end of the conversation is at its end, and is kept there when more arrives.
const AT_END_PX = 8
// When the list of requests changes, no request takes a Deny or an answer for this long: any of them may have moved
// under the mouse, and the click was meant for another.
const MOVED_MS = 500

// --- looks: Hermes' theme variables where it ships no class ------------------------------------

const CARD = 'var(--ui-bg-card)' // a tile, a bubble
// What needs the reader lies lighter than a card in either theme (Hermes sets `color-scheme` with its theme),
// code on it is set off darker. Surface sets the two variables.
const SURFACES = {
  '--ccs-raised':
    'light-dark(var(--portal-surface-elevated, var(--ui-bg-elevated)), var(--portal-surface-selected, var(--ui-bg-tertiary)))',
  '--ccs-sunk': 'light-dark(var(--ui-bg-tertiary), var(--ui-chat-surface-background))'
}
const RAISED = { background: 'var(--ccs-raised)', boxShadow: 'inset 0 0 0 1px var(--ui-stroke-tertiary)' }
const SUNK = 'var(--ccs-sunk)'
const HAIRLINE = '1px solid var(--ui-stroke-tertiary)'
const RADIUS = 'var(--portal-radius-card, 4px)'
const SURFACE_RADIUS = 'var(--portal-radius-surface, 6px)' // a bubble, a request
const FOCUS = 'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring'
const TEXT = 'whitespace-pre-wrap break-words text-sm leading-relaxed'
const CODE = 'whitespace-pre-wrap break-words font-mono text-xs leading-relaxed'
const QUIET = 'text-xs text-muted-foreground'
const FAILURE = 'whitespace-pre-wrap break-words text-sm text-destructive'
const PAGE_TOP = 'var(--portal-page-top, 1rem)'
// The session view's column, centred in the page; the conversation scrolls over the page's whole width.
const MIDDLE = {
  boxSizing: 'border-box',
  width: '100%',
  maxWidth: 'calc(50rem + 2 * var(--page-content-inset, 1rem))',
  marginInline: 'auto',
  paddingInline: 'var(--page-content-inset, 1rem)'
}
// Header, conversation and message box keep the same room for a scrollbar, so their columns line up.
const GUTTER = { scrollbarGutter: 'stable both-edges' }

// --- what the backend sends --------------------------------------------------------------------

function isOverview(data) {
  return (
    data !== null &&
    typeof data === 'object' &&
    !Array.isArray(data) &&
    typeof data.generatedAt === 'number' &&
    Array.isArray(data.hosts) &&
    data.hosts.every(h => h !== null && typeof h === 'object' && typeof h.host === 'string' && Array.isArray(h.sessions))
  )
}

function text(value) {
  return value === null || value === undefined ? '' : String(value)
}

/** What went wrong, in the backend's words: `ctx.rest` hands on an HTTP failure as `500: {"detail":"…"}`, on
 *  Desktop inside the IPC bridge's `Error invoking remote method 'hermes:api': Error: …`. */
function errorText(err) {
  const message = text(err && typeof err === 'object' && 'message' in err ? err.message : err)
  try {
    const { detail } = JSON.parse(message.replace(/^Error invoking remote method '[^']*': (?:\w*Error: )?/, '').replace(/^\d{3}: /, ''))
    if (typeof detail === 'string' && detail) return detail
  } catch {
    // not that form: the message itself
  }
  return message || 'request failed'
}

/** For the UI kit's ConfirmDialog, which prints the message of what its `onConfirm` rejects with. */
const inPlainWords = err => {
  throw new Error(errorText(err))
}

/** Seconds as a number with the unit of their largest part: "45 s", "2 min", "1 h", "3 d". */
function age(seconds) {
  const s = Math.max(0, Math.floor(seconds))
  if (s < 60) return `${s} s`
  if (s < 3600) return `${Math.floor(s / 60)} min`
  if (s < 86400) return `${Math.floor(s / 3600)} h`
  return `${Math.floor(s / 86400)} d`
}

/** A folder as the page shows it: the part up to the user's home as `~`. Dialogs name the full path. */
function shortFolder(folder) {
  const path = text(folder)
  const home = path.match(/^(?:\/home\/[^/]+|\/Users\/[^/]+|\/root|[A-Za-z]:[\\/]Users[\\/][^\\/]+)(?=[\\/]|$)/)
  return home ? `~${path.slice(home[0].length).replaceAll('\\', '/')}` : path
}

const OWNER = { own: 'Started by Hermes', followed: 'Followed by Hermes' }
const ownerOf = session => OWNER[session.tracking] ?? 'Started elsewhere'

function isWorking(session) {
  // An interactive session has no state; busy is its working.
  return !!session && (session.state === 'working' || (!session.state && session.status === 'busy'))
}

/** What a session is doing in plain words: `rank` sorts the tiles, `needs` counts it under "Needs you". */
function stateOf(session) {
  const { state, status, waitingFor } = session
  if (state === 'blocked') {
    if (WAITS_FOR_APPROVAL.includes(waitingFor)) return { word: 'Needs your approval', tone: 'warn', rank: 0, needs: true }
    // Blocked and idle without a reason: it asked in plain text and ended its turn (k56).
    if (WAITS_FOR_ANSWER.includes(waitingFor) || (!waitingFor && status === 'idle')) {
      return { word: 'Has a question', tone: 'warn', rank: 1, needs: true }
    }
    // A foreign session that says nothing at all: mostly one whose process is long gone. Of the others the
    // watcher reports it.
    if (!waitingFor && !status && session.tracking !== 'own' && session.tracking !== 'followed') {
      return { word: 'Waiting', tone: 'muted', rank: 5, needs: false }
    }
    return { word: 'Waiting', tone: 'warn', rank: 2, needs: true }
  }
  if (state === 'failed') return { word: 'Failed', tone: 'bad', rank: 3, needs: true }
  if (isWorking(session)) return { word: 'Working', tone: 'good', rank: 4, needs: false }
  const word = { done: 'Finished', stopped: 'Stopped' }[state] ?? (text(state || status) || 'Unknown')
  return { word, tone: 'muted', rank: 5, needs: false }
}

const sessionsOf = row => row.sessions.filter(s => s !== null && typeof s === 'object')

/** The session `id` of host `host` in an overview, or null. */
function findSession(data, host, id) {
  const row = data ? data.hosts.find(h => h.host === host) : null
  return (row && sessionsOf(row).find(s => s.id === id)) || null
}

/** What a frame shows of a session, without its age (which moves on in every frame). */
function signature(session) {
  if (!session) return ''
  const { ageS: _age, ...shown } = session
  return JSON.stringify(shown)
}

/** The open permission requests of a session, or of a host, that can be answered here ({ request_id, host, session,
 *  tool_name }); none from a backend that does not send them. */
function requestsOf(data, host, id) {
  if (!data || !Array.isArray(data.requests)) return []
  return data.requests.filter(p => isRequest(p) && p.host === host && (id === undefined || p.session === id))
}
const stampOf = requests => requests.map(p => p.request_id).join('\n')

/** What the page needs to open a session. */
const toOpen = (host, s) => ({ host, id: text(s.id), name: text(s.name), folder: text(s.folder) })

const NOTHING_YET = { data: null, error: null, skew: Infinity }

/** The one source of the page, the column and the status bar item. `join(isPage, onChange)` returns what leaves again:
 *  the socket and the timers run while somebody is in, as a page's while one of them is the page. `view()` is what
 *  came last, there at once for who joins later. */
function createFeed(ctx, onTitle = () => {}) {
  const members = new Set()
  let view = NOTHING_YET
  let running = null // { isPage, stop }
  let stopped = false
  let wanted = null // the session the page is to open (toOpen)

  const tell = () => [...members].forEach(m => m.onChange())
  const show = next => {
    view = next
    tell()
  }

  const start = isPage => {
    const as = isPage ? '' : '?view=standby'
    let gone = false
    let frames = 0 // valid frames so far
    let lastFrame = 0 // Date.now() of the last valid frame
    const take = data => {
      if (gone || !isOverview(data)) return false
      // `skew`: this clock minus the backend's, at the least delay seen. Ages count from `generatedAt` with it, so a
      // frame that repeats older data, or arrives late, never turns them back (k112).
      if (typeof data.title === 'string' && data.title.trim()) onTitle(data.title.trim())
      show({ data, error: null, skew: Math.min(view.skew, Date.now() - data.generatedAt) })
      return true
    }
    const poll = () => {
      if (frames && Date.now() - lastFrame <= QUIET_MS) return // the socket carries the data
      const seen = frames
      ctx.rest(`/overview${as}`).then(
        data => {
          if (frames === seen) take(data) // a frame since is newer
        },
        err => {
          if (!gone && frames === seen) show({ ...view, error: errorText(err) })
        }
      )
    }
    const stopPolling = ctx.setInterval(poll, POLL_MS)
    const closeSocket = ctx.socket(`/events${as}`, data => {
      if (take(data)) {
        frames += 1
        lastFrame = Date.now()
      }
    })
    const stopTick = ctx.setInterval(tell, AGE_TICK_MS)
    poll()
    return {
      isPage,
      stop: () => {
        gone = true
        closeSocket()
        stopPolling()
        stopTick()
      }
    }
  }

  const adjust = () => {
    const isPage = [...members].some(m => m.isPage)
    if (running && members.size && !stopped && running.isPage === isPage) return
    running?.stop()
    running = null
    if (members.size && !stopped) running = start(isPage)
    else view = NOTHING_YET // nobody keeps it up to date
  }

  return {
    view: () => view,
    join: (isPage, onChange) => {
      const member = { isPage, onChange }
      members.add(member)
      adjust()
      return () => {
        members.delete(member)
        adjust()
      }
    },
    /** The plugin unloads. */
    stop: () => {
      stopped = true
      adjust()
    },
    wanted: () => wanted,
    want: session => {
      wanted = session
      if (session) tell()
    }
  }
}

/** The feed's view for a component, with `since`: the seconds since the backend made it. */
function useFeed(feed, isPage) {
  const [, draw] = useState(0)
  useEffect(() => {
    const again = () => draw(n => n + 1)
    const leave = feed.join(isPage, again)
    again() // what came between the first render and now
    return leave
  }, [feed, isPage])
  const { data, error, skew } = feed.view()
  return { data, error, since: data ? Math.max(0, (Date.now() - skew - data.generatedAt) / 1000) : 0 }
}

const isText = v => typeof v === 'string'
const isTextOrNone = v => v === undefined || typeof v === 'string'

/** One entry of the transcript answer (card k131; fields in tests/unit/test_transcript_messages.py). */
function isEntry(e) {
  if (e === null || typeof e !== 'object' || !Number.isInteger(e.line)) return false
  switch (e.kind) {
    case 'user':
    case 'assistant':
    case 'notice':
      return isText(e.text)
    case 'command':
      return isText(e.name) && isTextOrNone(e.args) && isTextOrNone(e.output)
    case 'bash':
      return isText(e.command) && isTextOrNone(e.output)
    case 'peer':
      return isText(e.from) && isText(e.text)
    case 'tool':
      return isText(e.name) && isTextOrNone(e.id) && isTextOrNone(e.summary) && isTextOrNone(e.input)
    case 'result':
      return isText(e.toolUseId) && isText(e.text)
    default:
      return false
  }
}

function isTranscript(data) {
  return (
    data !== null &&
    typeof data === 'object' &&
    !Array.isArray(data) &&
    Array.isArray(data.entries) &&
    Number.isInteger(data.mark) &&
    data.mark >= 0 &&
    data.entries.every(isEntry)
  )
}

const isAside = e => e.kind === 'notice' || e.kind === 'result' // neither counts nor ends a run of tool calls

/** Entries of one answer with what React needs to find them again. `key`: line, kind and tool id, with a
 *  counter for those that share them, never the place in the list. `run`, on a tool call: the key of the first
 *  call of its run. Both stay when the view drops its oldest entries (k133). The argument `run` is the run the
 *  entries go on with. */
function keyed(entries, run = null) {
  const seen = new Map()
  return entries.map(e => {
    const base = [e.line, e.kind, e.id ?? ''].join(':')
    const nth = seen.get(base) ?? 0
    seen.set(base, nth + 1)
    const key = `${base}:${nth}`
    if (!isAside(e)) run = e.kind === 'tool' ? run || key : null
    return e.kind === 'tool' ? { ...e, key, run } : { ...e, key }
  })
}

/** The run of tool calls that is still open at the end of `entries`, or null. */
const lastRun = entries => entries.findLast(e => !isAside(e))?.run ?? null

/** The entries as the view shows them: `{ key, entry }`, or `{ key, calls }` for a run of tool calls. A notice
 *  within a run comes after it; results are shown under their calls. */
function blocksOf(entries) {
  const blocks = []
  let run = null
  for (const entry of entries) {
    if (entry.kind === 'tool') {
      if (!run) blocks.push((run = { key: `run:${entry.run}`, calls: [] }))
      run.calls.push(entry)
    } else if (entry.kind !== 'result') {
      if (!isAside(entry)) run = null
      blocks.push({ key: entry.key, entry })
    }
  }
  return blocks
}

// --- shared parts ------------------------------------------------------------------------------

/** The state in one mark: a chip when the session waits for the reader, else a dot and the word. */
function StateMark({ state }) {
  const dot = jsx(StatusDot, { tone: state.tone, className: 'shrink-0' })
  if (state.tone === 'warn') return jsxs(Badge, { variant: 'warn', children: [dot, state.word] })
  const ink = { bad: 'text-destructive', good: 'text-foreground' }[state.tone] ?? 'text-muted-foreground'
  return jsxs('span', {
    className: `inline-flex min-w-0 items-center gap-1.5 text-xs font-medium ${ink}`,
    children: [dot, jsx('span', { className: 'min-w-0 truncate', children: state.word })]
  })
}

/** The page's frame in the redesign: the marks Hermes' own pages carry (DESIGN.md, page stage). */
function Surface({ className, children }) {
  return jsxs('div', { 'data-page-surface': '', className: `h-full min-h-0 ${className}`, style: SURFACES, children })
}

const spoken = word => jsx('span', { className: 'sr-only', children: word })

// --- the overview ------------------------------------------------------------------------------

/** One session: the whole tile is the button that opens it. The fill sits on the list item, so that the
 *  button's hover lies over it. `landing`: the ref that takes the focus when the reader comes back, or undefined. */
function Tile({ session, since, onOpen, landing }) {
  const state = stateOf(session)
  return jsx('li', {
    className: 'flex min-w-0',
    style: { ...(state.needs ? RAISED : { background: CARD }), borderRadius: RADIUS },
    children: jsxs(RowButton, {
      ref: landing,
      className: `flex w-full min-w-0 cursor-pointer flex-col gap-3 px-4 py-4 text-left transition-colors hover:bg-(--ui-row-hover-background) ${FOCUS}`,
      style: { minHeight: '8.5rem', borderRadius: RADIUS },
      onClick: () => onOpen(session),
      children: [
        jsxs('span', {
          className: 'flex min-h-6 items-center justify-between gap-3',
          children: [
            jsx(StateMark, { state }),
            typeof session.ageS === 'number'
              ? jsx('span', { className: `shrink-0 ${QUIET}`, children: age(session.ageS + since) })
              : null
          ]
        }),
        jsxs('span', {
          className: 'flex min-w-0 flex-col gap-1',
          children: [
            jsx('span', {
              className: 'text-base font-semibold leading-snug',
              style: { ...clamp(3), overflowWrap: 'anywhere' },
              children: text(session.name || session.id)
            }),
            jsx('span', { className: `truncate font-mono ${QUIET}`, children: shortFolder(session.folder) })
          ]
        }),
        jsx('span', { className: `mt-auto ${QUIET}`, children: ownerOf(session) })
      ]
    })
  })
}

/** At most `lines` lines, then an ellipsis. */
const clamp = lines => ({ display: '-webkit-box', WebkitBoxOrient: 'vertical', WebkitLineClamp: lines, overflow: 'hidden' })

const GRID = { gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 290px), 1fr))' }

/** A host that does not answer: the sentence, and what ssh said behind "Details". */
function Unreachable({ error, lastAnswer }) {
  const [open, setOpen] = useState(false)
  return jsxs('div', {
    className: 'flex min-w-0 flex-col items-start gap-2 px-4 py-4 text-sm text-muted-foreground',
    style: { background: CARD, borderRadius: RADIUS },
    children: [
      jsx('p', {
        children: `This host does not answer. ${lastAnswer ? `Last answer ${lastAnswer} ago.` : 'It has not answered yet.'}`
      }),
      error
        ? jsxs(RowButton, {
            className: `flex min-h-6 cursor-pointer items-center gap-1.5 text-xs font-medium hover:text-foreground ${FOCUS}`,
            'aria-expanded': open,
            onClick: () => setOpen(o => !o),
            children: [jsx(DisclosureCaret, { open }), 'Details']
          })
        : null,
      open ? jsx(LogView, { className: 'w-full', style: { maxHeight: '12rem' }, children: text(error) }) : null
    ]
  })
}

/** One host: its name, whether it answers, its number of sessions, and the tiles the filter leaves. */
function HostSection({ row, tiles, generatedAt, since, onOpen, cameFrom, landing }) {
  const reachable = row.reachable !== false
  const total = sessionsOf(row).length
  return jsxs('section', {
    className: 'flex min-w-0 flex-col gap-3',
    children: [
      jsxs('div', {
        className: 'flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1',
        children: [
          jsx('h2', {
            className: 'min-w-0 text-xl font-normal',
            style: { fontFamily: 'var(--portal-font-display, inherit)', overflowWrap: 'anywhere' },
            children: text(row.host)
          }),
          jsxs('span', {
            className: `inline-flex items-center gap-1.5 ${QUIET}`,
            children: [jsx(StatusDot, { tone: reachable ? 'good' : 'bad' }), reachable ? 'Connected' : 'Unreachable']
          }),
          reachable && total
            ? jsx('span', { className: `ml-auto ${QUIET}`, children: total === 1 ? '1 session' : `${total} sessions` })
            : null
        ]
      }),
      reachable
        ? null
        : jsx(Unreachable, {
            error: row.error,
            lastAnswer: typeof row.lastGoodAt === 'number' ? age((generatedAt - row.lastGoodAt) / 1000 + since) : null
          }),
      reachable && !total ? jsx('p', { className: 'text-sm text-muted-foreground', children: 'No sessions.' }) : null,
      tiles.length
        ? jsx('ul', {
            className: 'grid gap-3',
            style: GRID,
            children: tiles.map(s =>
              jsx(
                Tile,
                { session: s, since, onOpen, landing: cameFrom && cameFrom.id === text(s.id) ? landing : undefined },
                `${text(s.id)}:${text(s.sessionId)}`
              )
            )
          })
        : null
    ]
  })
}

/** The page's shape while the first answer is out. */
function LoadingHosts() {
  return jsxs('div', {
    role: 'status',
    'aria-label': 'Asking the hosts',
    className: 'flex flex-col gap-3',
    children: [
      jsx(Skeleton, { className: 'h-5 w-40' }),
      jsx('div', {
        className: 'grid gap-3',
        style: GRID,
        children: [0, 1, 2].map(n => jsx(Skeleton, { style: { height: '8.5rem', borderRadius: RADIUS } }, n))
      })
    ]
  })
}

/** An empty state on the page's column: on a page stage the redesign lets its card stand out by this inset. */
function Nothing(props) {
  return jsx('div', { style: { paddingInline: 'var(--portal-settings-inset, 0px)' }, children: jsx(EmptyState, props) })
}

const FILTERS = [
  { id: 'all', label: 'All', keep: () => true },
  { id: 'needs', label: 'Needs you', keep: s => stateOf(s).needs, none: 'Nothing needs you right now.' },
  { id: 'working', label: 'Working', keep: isWorking, none: 'No session is working right now.' }
]

/** `cameFrom`: the session the reader comes back from ({ host, id }), or null. Its tile takes the focus, once. */
function Overview({ title, data, error, since, filter, onFilter, onOpen, cameFrom }) {
  const landing = useRef(null)
  useEffect(() => {
    if (landing.current) landing.current.focus()
  }, [])
  const hosts = data ? data.hosts : []
  const all = hosts.flatMap(sessionsOf)
  const active = FILTERS.find(f => f.id === filter)
  const sections = hosts
    .map(row => ({
      row,
      tiles: sessionsOf(row)
        .filter(active.keep)
        .sort((a, b) => stateOf(a).rank - stateOf(b).rank)
    }))
    .filter(({ tiles }) => filter === 'all' || tiles.length)
  return jsxs(Surface, {
    className: '',
    children: jsxs('div', {
      className: 'page-stage h-full min-h-0 overflow-y-auto px-4',
      'data-scrolls': '',
      style: { paddingBlock: `${PAGE_TOP} 3rem` },
      children: [
        jsx(PanelHeader, {
          title: title,
          actions: hosts.length
            ? jsx(SegmentedControl, {
                sizing: 'content',
                value: filter,
                onChange: onFilter,
                options: FILTERS.map(f => ({ id: f.id, label: `${f.label} ${all.filter(f.keep).length}` }))
              })
            : null
        }),
        jsxs('div', {
          className: 'flex min-w-0 flex-col',
          style: { gap: '2.5rem' },
          children: [
            data && error ? jsx('p', { className: FAILURE, children: `Not up to date: ${error}` }) : null,
            !data && error ? jsx(ErrorState, { title: 'The hosts could not be asked', description: error }) : null,
            !data && !error ? jsx(LoadingHosts, {}) : null,
            data && !hosts.length
              ? jsx(Nothing, {
                  title: 'No hosts yet.',
                  description: 'Ask Hermes to take up a host, by the name you use for it with ssh.'
                })
              : null,
            hosts.length && !sections.length ? jsx(Nothing, { title: active.none }) : null,
            ...sections.map(({ row, tiles }) =>
              jsx(
                HostSection,
                {
                  row,
                  tiles,
                  generatedAt: data.generatedAt,
                  since,
                  onOpen: s => onOpen(row.host, s),
                  cameFrom: cameFrom && cameFrom.host === row.host ? cameFrom : null,
                  landing
                },
                `host:${row.host}`
              )
            )
          ]
        })
      ]
    })
  })
}

// --- the conversation --------------------------------------------------------------------------

/** Whether a row is open, and its click. `onToggled` runs once the row has its new height. */
function useRow(onToggled) {
  const [open, setOpen] = useState(false)
  const drawn = useRef(open)
  useLayoutEffect(() => {
    if (drawn.current === open) return
    drawn.current = open
    onToggled()
  }, [open])
  return [open, () => setOpen(o => !o)]
}

/** A tool call: its name and summary; a click shows its input and its result. */
function ToolCall({ call, result, onToggled }) {
  const [open, toggle] = useRow(onToggled)
  const failed = !!result && result.isError === true
  const caption = `font-medium ${QUIET}`
  return jsxs('li', {
    className: 'flex min-w-0 flex-col',
    children: [
      jsxs(RowButton, {
        className: `flex min-h-8 w-full min-w-0 cursor-pointer items-center gap-3 text-left text-xs text-muted-foreground hover:text-foreground ${FOCUS}`,
        'aria-expanded': open,
        onClick: toggle,
        children: [
          jsx(DisclosureCaret, { open }),
          jsx('span', {
            className: 'shrink-0 font-medium text-foreground',
            style: { minWidth: '3rem' },
            children: text(call.name)
          }),
          jsx('span', { className: 'min-w-0 flex-1 truncate font-mono', children: text(call.summary) }),
          failed ? jsx('span', { className: 'shrink-0 text-destructive', children: 'error' }) : null
        ]
      }),
      open
        ? jsxs('div', {
            className: 'flex min-w-0 flex-col gap-1 pb-3 pl-6',
            children: [
              jsx('span', { className: caption, children: 'Input' }),
              jsx('div', { className: CODE, children: text(call.input) || '(none)' }),
              jsx('span', { className: `pt-2 ${caption}`, children: 'Result' }),
              jsx('div', { className: CODE, children: result ? result.text || '(empty)' : 'No result yet.' })
            ]
          })
        : null
    ]
  })
}

/** A run of tool calls as one row, "6 steps"; a click lists the calls. */
function Steps({ calls, results, onToggled }) {
  const [open, toggle] = useRow(onToggled)
  const resultOf = call => (call.id ? results.get(call.id) : undefined)
  const failed = calls.filter(c => resultOf(c)?.isError === true).length
  return jsxs('li', {
    className: 'flex min-w-0 flex-col',
    children: [
      jsxs(RowButton, {
        className: `flex min-h-10 w-full cursor-pointer items-center gap-2.5 px-3.5 text-left text-xs text-muted-foreground transition-colors hover:bg-(--ui-row-hover-background) hover:text-foreground ${FOCUS}`,
        style: { border: '1px dashed var(--ui-stroke-secondary)', borderRadius: RADIUS },
        'aria-expanded': open,
        onClick: toggle,
        children: [
          jsx(DisclosureCaret, { open }),
          jsx('span', { children: calls.length === 1 ? '1 step' : `${calls.length} steps` }),
          failed ? jsx('span', { className: 'ml-auto text-destructive', children: `${failed} failed` }) : null
        ]
      }),
      open
        ? jsx('ol', {
            className: 'flex min-w-0 flex-col px-3.5 pt-1.5',
            children: calls.map(c => jsx(ToolCall, { call: c, result: resultOf(c), onToggled }, c.key))
          })
        : null
    ]
  })
}

/** What reached the session from outside, on the right: the user's words, a command, a peer's message. */
function Incoming({ speaker, caption, body, code, output }) {
  return jsxs('li', {
    className: 'flex min-w-0 flex-col gap-1 self-end px-3.5 py-2.5',
    style: {
      maxWidth: 'min(36rem, 88%)',
      borderRadius: SURFACE_RADIUS,
      ...(code ? { border: HAIRLINE } : { background: CARD })
    },
    children: [
      speaker ? spoken(speaker) : null,
      caption ? jsx('span', { className: `break-words ${QUIET}`, children: caption }) : null,
      jsx('div', { className: code ? CODE : TEXT, children: body }),
      output ? jsx('div', { className: `${CODE} text-muted-foreground`, children: output }) : null
    ]
  })
}

/** One entry that is no tool call. */
function Said({ entry }) {
  switch (entry.kind) {
    case 'user':
      return jsx(Incoming, { speaker: 'You', body: entry.text })
    case 'command':
      return jsx(Incoming, {
        speaker: 'Command',
        code: true,
        body: entry.args ? `${entry.name} ${entry.args}` : entry.name,
        output: entry.output
      })
    case 'bash':
      return jsx(Incoming, { speaker: 'Shell', code: true, body: `$ ${entry.command}`, output: entry.output })
    case 'peer':
      return jsx(Incoming, { caption: `from ${entry.from}`, body: entry.text })
    case 'notice':
      return jsx('li', { className: `whitespace-pre-wrap break-words text-center ${QUIET}`, children: entry.text })
    default:
      return jsxs('li', {
        className: 'min-w-0',
        style: { maxWidth: '68ch' },
        children: [spoken('Claude'), jsx('div', { className: TEXT, children: entry.text })]
      })
  }
}

const EMPTY_VIEW = {
  entries: [],
  messages: FIRST_MESSAGES, // what the last full answer was asked for
  more: false, // the backend has older ones a larger number would bring
  omitted: false, // older ones are missing, whether or not they can be had
  missing: false, // the session has no transcript yet (k153)
  error: null,
  loaded: false
}

/** The view after a full answer (a first read, a reset, an older read), or with an answer from the mark added. */
function viewWith(view, data, full, messages) {
  const known = new Set(full ? [] : view.entries.map(e => e.key))
  const added = keyed(data.entries, full ? null : lastRun(view.entries)).filter(e => !known.has(e.key))
  const all = full ? added : [...view.entries, ...added]
  const dropped = all.length > KEEP_ENTRIES
  const from = full ? data : view
  return {
    entries: dropped ? all.slice(-KEEP_ENTRIES) : all,
    messages,
    // A full answer holds fewer entries than the view keeps: once some were dropped, none would come back.
    more: from.more === true && !dropped,
    omitted: from.omitted === true || dropped,
    missing: data.missing === true,
    error: null,
    loaded: true
  }
}

const isAtEnd = el => el.scrollHeight - el.clientHeight - el.scrollTop <= AT_END_PX

/** What a blocked session waits for, in the same reading as the tile's; '' when it does not say. */
function waitsFor(session) {
  const { word } = stateOf(session)
  return { 'Needs your approval': 'an approval', 'Has a question': 'an answer' }[word] ?? text(session.waitingFor)
}

/** The conversation of a session that has no transcript yet, and what a waiting one waits for (k153). An
 *  interactive session has no state: its status says that it waits, in the words of a blocked one. */
function NoMessages({ session }) {
  const asks = !!session && !session.state && session.status === 'waiting' && !!text(session.waitingFor)
  if (!asks && session?.state !== 'blocked') return jsx(EmptyState, { title: 'No messages yet' })
  const what = waitsFor({ ...session, state: 'blocked' })
  return jsx(EmptyState, {
    title: 'No messages yet',
    description: what ? `It waits for ${what}.` : 'It is blocked and does not say why.'
  })
}

/** A read that failed: the sentence, what the backend said behind "Details", and Retry. */
function ReadError({ error, onRetry }) {
  return jsxs('div', {
    className: 'flex min-w-0 flex-col items-start gap-2',
    children: [
      jsx('p', { role: 'alert', className: FAILURE, children: 'The conversation could not be read.' }),
      jsxs('details', {
        className: 'w-full min-w-0',
        children: [
          jsx('summary', { className: `w-fit cursor-pointer ${QUIET} ${FOCUS}`, children: 'Details' }),
          jsx(LogView, { className: 'mt-2 w-full', style: { maxHeight: '12rem' }, children: error })
        ]
      }),
      jsx(Button, { variant: 'outline', size: 'sm', onClick: onRetry, children: 'Retry' })
    ]
  })
}

/** The conversation of one session, read from its transcript and read on while it changes. It starts at
 *  its end and keeps a reader who is at the end there when more arrives; one who scrolled up stays put. */
function Conversation({ ctx, host, id, session }) {
  const [view, setView] = useState(EMPTY_VIEW)
  const [older, setOlder] = useState({ pending: false, error: null })
  const reader = useRef(null)
  const box = useRef(null) // the scrolling element
  const atEnd = useRef(true) // whether the reader is at the end
  const place = useRef(null) // where a reader is to stay when older messages come in above
  const shown = useRef(view)
  shown.current = view
  const sig = signature(session)
  const seen = useRef(sig)
  const working = isWorking(session)

  useEffect(() => {
    const r = { gone: false, mark: null, messages: FIRST_MESSAGES, pending: false, again: false, older: 0 }

    /** An older read: the last `n` messages in place of the view, whose reader stays where they are. */
    const takeOlder = (data, n) => {
      const old = shown.current.entries
      setOlder({ pending: false, error: null })
      if (data.mark >= r.mark && old.length && !(data.entries[0]?.line <= old[0].line)) {
        // Reading along has gathered more than the backend's limit gives: keep what is there.
        setView(v => ({ ...v, more: false, omitted: true }))
        return
      }
      const el = box.current
      if (el) {
        // A reader who scrolled up stays by the oldest block shown: the answer may bring new messages below too.
        const block = isAtEnd(el) ? null : el.querySelector?.('ol > li')
        place.current = { toEnd: el.scrollHeight - el.scrollTop, top: el.scrollTop, block, blockTop: block?.offsetTop }
      }
      r.mark = data.mark
      r.messages = n
      setView(v => viewWith(v, data, true, n))
    }

    const take = data => {
      const full = r.mark === null || data.reset === true
      r.mark = data.mark
      if (full) atEnd.current = true
      else if (box.current) atEnd.current = isAtEnd(box.current) // an opened row may have moved the end away
      const n = r.messages
      setView(v => viewWith(v, data, full, n))
    }

    // One question at a time: read-along and older reads never overlap, so nothing is lost or shown twice.
    const ask = () => {
      if (r.gone || r.pending) return
      r.pending = true
      const n = r.older
      r.older = 0
      const after = n || r.mark === null ? '' : `&after=${r.mark}`
      ctx
        .rest(`/transcript?host=${encodeURIComponent(host)}&session=${encodeURIComponent(id)}${after}&messages=${n || r.messages}`)
        .then(data => {
          if (r.gone) return
          if (isTranscript(data)) {
            if (!n) take(data)
            else if (data.missing === true) throw new Error('the transcript is gone')
            else takeOlder(data, n)
          } else if (n || r.mark === null) throw new Error('unexpected answer') // from the mark it changes nothing
        })
        .catch(err => {
          if (r.gone) return
          if (n) setOlder({ pending: false, error: errorText(err) })
          else setView(v => ({ ...v, error: errorText(err) }))
        })
        .finally(() => {
          r.pending = false
          if (r.gone || !(r.older || r.again)) return
          if (!r.older) r.again = false
          ask()
        })
    }
    r.tick = ask
    // A change that comes while a question is out is asked after it: the answer may predate the change.
    r.change = () => {
      if (r.pending) r.again = true
      else ask()
    }
    r.showOlder = n => {
      r.older = n
      ask()
    }
    reader.current = r
    ask()
    return () => {
      r.gone = true
      reader.current = null
    }
  }, [ctx, host, id])

  useEffect(() => {
    if (seen.current === sig) return
    seen.current = sig
    if (reader.current) reader.current.change()
  }, [sig])

  useEffect(() => {
    if (!working) return undefined
    return ctx.setInterval(() => {
      if (reader.current) reader.current.tick()
    }, READ_MS)
  }, [ctx, host, id, working])

  const { entries, error, loaded } = view

  // After an answer is shown: older messages leave the reader where they were; else to the end, when the
  // reader was there.
  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const at = place.current
    place.current = null
    if (at?.block?.isConnected) el.scrollTop = at.top + at.block.offsetTop - at.blockTop
    else if (at) el.scrollTop = el.scrollHeight - at.toEnd
    else if (atEnd.current) el.scrollTop = el.scrollHeight
  }, [entries])

  // A permission request that appears below makes the conversation shorter: a reader at the end stays there.
  useEffect(() => {
    const el = box.current
    if (!el || typeof ResizeObserver === 'undefined') return undefined
    const watch = new ResizeObserver(() => {
      if (atEnd.current) el.scrollTop = el.scrollHeight
    })
    watch.observe(el)
    return () => watch.disconnect()
  }, [])

  // The reader scrolled, or opened or closed a row, which moves the end without a scroll.
  const look = () => {
    if (box.current) atEnd.current = isAtEnd(box.current)
  }

  const results = new Map()
  for (const e of entries) if (e.kind === 'result') results.set(e.toolUseId, e)
  const blocks = blocksOf(entries)
  // Reading along may have gathered more than the last full answer: the next step has to bring older ones.
  const units = blocks.filter(b => b.calls || !isAside(b.entry)).length
  const next = view.more ? OLDER_STEPS.find(n => n > Math.max(view.messages, units)) : undefined
  const showOlder = () => {
    if (older.pending || !reader.current) return
    setOlder({ pending: true, error: null })
    reader.current.showOlder(next)
  }
  const retry = () => {
    if (!reader.current) return
    setView(v => ({ ...v, error: null })) // so that a Retry that fails again shows
    reader.current.change()
  }
  return jsx('div', {
    ref: box,
    onScroll: look,
    className: 'min-h-0 flex-1 overflow-y-auto',
    style: { ...GUTTER, minHeight: '7.5rem' },
    children: jsxs('div', {
      className: 'flex min-w-0 flex-col gap-6 py-6',
      style: MIDDLE,
      children: [
        !loaded && !error ? jsx(Loader, { className: 'size-12 self-center', label: 'Reading the conversation' }) : null,
        next
          ? jsx(Button, {
              variant: 'ghost',
              size: 'sm',
              className: 'self-center',
              disabled: older.pending,
              onClick: showOlder,
              children: 'Show older messages'
            })
          : null,
        !next && (view.more || view.omitted)
          ? jsx('p', { className: `text-center ${QUIET}`, children: 'Older messages are only in Claude Code itself.' })
          : null,
        older.error
          ? jsx('p', { role: 'alert', className: `text-center ${FAILURE}`, children: `The older messages could not be read: ${older.error}` })
          : null,
        loaded && view.missing ? jsx(NoMessages, { session }) : null,
        loaded && !view.missing && !blocks.length && !view.omitted ? jsx(EmptyState, { title: 'Nothing said yet.' }) : null,
        blocks.length
          ? jsx('ol', {
              className: 'flex min-w-0 flex-col gap-6',
              children: blocks.map(b =>
                b.calls ? jsx(Steps, { calls: b.calls, results, onToggled: look }, b.key) : jsx(Said, { entry: b.entry }, b.key)
              )
            })
          : null,
        error ? jsx(ReadError, { error, onRetry: retry }) : null
      ]
    })
  })
}

// --- working in the session --------------------------------------------------------------------

/** A tool input as lines `field: value`, string values as they are. */
function inputText(value) {
  if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
    return Object.entries(value)
      .map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`)
      .join('\n')
  }
  return typeof value === 'string' ? value : text(JSON.stringify(value))
}

function isRequest(p) {
  return (
    p !== null &&
    typeof p === 'object' &&
    typeof p.request_id === 'string' &&
    p.request_id !== '' &&
    typeof p.host === 'string' &&
    typeof p.session === 'string'
  )
}

/** A one-line field that grows with its text. */
const GROWS = { fieldSizing: 'content', maxHeight: '10rem', resize: 'none' }

/** The text box of the conversation view: what is typed goes to the session as the user's own words. */
function SendBox({ ctx, host, id }) {
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [shown, setShown] = useState(null) // { reply } | { note } | { error } of the last send
  const flight = useRef({ out: false, gone: false })

  useEffect(() => {
    const f = flight.current
    f.gone = false
    return () => {
      f.gone = true
    }
  }, [])

  const empty = !draft.trim()
  const send = () => {
    const f = flight.current
    if (f.out || empty) return
    f.out = true
    setBusy(true)
    setShown(null)
    const words = draft
    ctx
      .rest('/send', { method: 'POST', body: { host, session: id, text: words }, timeoutMs: SEND_TIMEOUT_MS })
      .then(
        data => {
          if (f.gone) return
          const result = data !== null && typeof data === 'object' ? data : {}
          if (result.status === 'not_sent') {
            setShown({ error: text(result.error) || 'Not sent.' })
            return
          }
          if (result.status === 'unknown') {
            // The backend's note is written for the model (k155).
            setShown({ error: 'The message may have arrived. Check the conversation before you send it again.' })
            return
          }
          setDraft(d => (d === words ? '' : d))
          setShown(
            result.status === 'replied' && typeof result.reply === 'string'
              ? { reply: result.reply }
              : { note: text(result.note) || 'Sent.' }
          )
        },
        err => {
          if (!f.gone) setShown({ error: errorText(err) })
        }
      )
      .finally(() => {
        f.out = false
        if (!f.gone) setBusy(false)
      })
  }

  return jsxs('div', {
    className: 'flex min-w-0 flex-col gap-2',
    children: [
      shown && shown.error ? jsx('p', { role: 'alert', className: FAILURE, children: shown.error }) : null,
      shown && shown.note
        ? jsx('p', { role: 'status', className: `whitespace-pre-wrap break-words ${QUIET}`, children: shown.note })
        : null,
      shown && typeof shown.reply === 'string'
        ? jsxs('div', {
            role: 'status',
            className: 'flex min-w-0 flex-col gap-1 overflow-y-auto',
            style: { maxHeight: '10rem' },
            children: [
              jsx('span', { className: `font-medium ${QUIET}`, children: 'Reply' }),
              jsx('div', { className: TEXT, children: shown.reply })
            ]
          })
        : null,
      jsxs('div', {
        className: 'flex min-w-0 items-end gap-2',
        children: [
          jsx(Textarea, {
            'aria-label': 'Message to this session',
            className: 'min-h-9 flex-1',
            style: GROWS,
            value: draft,
            onChange: event => setDraft(event.target.value),
            placeholder: 'Write to this session',
            rows: 1
          }),
          jsx(Button, { variant: 'outline', onClick: send, disabled: busy || empty, children: busy ? 'Sending…' : 'Send' })
        ]
      })
    ]
  })
}

/** The kept text of an input the backend stored cut (judge._bounded_input: over 4096 characters it is
 *  `{"truncated": "<the first 4096 of its JSON>"}`; a plan over 16 KB comes as `plan` with `plan_cut`,
 *  watcher._plan_input), or null. */
function cutText(tool, input) {
  if (input === null || typeof input !== 'object') return null
  if (tool === PLAN_TOOL && input.plan_cut === true && typeof input.plan === 'string') return input.plan
  return Object.keys(input).length === 1 && typeof input.truncated === 'string' ? input.truncated : null
}

/** Says, before a cut input, that it is cut and, where it can be allowed, what the yes covers. */
function CutNotice({ tool }) {
  return jsx('span', {
    className: 'block text-sm font-semibold text-ds-warning',
    children: `This input is cut: the rest is not shown here.${tool === ASK_TOOL ? '' : ' Allow approves all of it.'}`
  })
}

/** The question(s) of an AskUserQuestion request as text: each question, then its options. */
function questionText(value) {
  const questions = value !== null && typeof value === 'object' ? value.questions : null
  if (!Array.isArray(questions) || !questions.length) return inputText(value)
  return questions
    .map(q => {
      if (q === null || typeof q !== 'object') return text(JSON.stringify(q))
      const options = Array.isArray(q.options) ? q.options : []
      return [text(q.question), ...options.map(o => `- ${o !== null && typeof o === 'object' ? text(o.label) : text(o)}`)].join('\n')
    })
    .join('\n\n')
}

/** The field of a request's input that is shown as it is, by tool. */
const MAIN_FIELD = new Map([
  ['Bash', 'command'],
  [PLAN_TOOL, 'plan']
])

/** A request's input as text: `main`, the field shown as it is (or, without one, all fields), and `others`,
 *  the fields besides it. All that the backend sent is there; what it cut off (`cutText`), CutNotice says. */
function inputParts(tool, input) {
  const cut = cutText(tool, input)
  if (cut !== null) {
    const { truncated, plan, plan_cut, ...rest } = input
    return { main: cut, others: inputText(rest) }
  }
  const field = MAIN_FIELD.get(tool)
  if (!field || input === null || typeof input !== 'object' || typeof input[field] !== 'string') {
    return { main: inputText(input), others: '' }
  }
  const { [field]: main, ...rest } = input
  return { main, others: inputText(rest) }
}

/** What a request wants to do: a Bash command as it is typed, a plan as text, any other tool's input field by
 *  field. */
function RequestedInput({ tool, input }) {
  const { main, others } = inputParts(tool, input)
  const isPlan = tool === PLAN_TOOL
  return jsxs('div', {
    className: 'flex min-w-0 flex-col gap-2',
    children: [
      cutText(tool, input) === null ? null : jsx(CutNotice, { tool }),
      jsx(isPlan ? 'div' : 'code', {
        className: `block px-3.5 py-3 ${isPlan ? TEXT : CODE}`,
        style: { background: SUNK, borderRadius: RADIUS },
        children: main
      }),
      others ? jsx('div', { className: `${CODE} text-muted-foreground`, children: others }) : null
    ]
  })
}

const RAISED_BLOCK = { ...RAISED, borderRadius: SURFACE_RADIUS }

function BlockTitle({ children }) {
  return jsx('h2', { className: 'text-base font-semibold leading-snug', style: { overflowWrap: 'anywhere' }, children })
}

const TITLES = new Map([
  [ASK_TOOL, 'Claude asks'],
  [PLAN_TOOL, 'Approve this plan?'],
  ['Bash', 'Allow this command?']
])
const titleOf = p => TITLES.get(p.tool_name) ?? `Allow ${text(p.tool_name)}?`

/** Why a request is open. A question and a plan are always the user's: that the judge (judge.py, watcher.py)
 *  was not asked about one tells the reader nothing. */
function reasonOf(p) {
  const reason = text(p.reason)
  const always = p.tool_name === ASK_TOOL || p.tool_name === PLAN_TOOL
  return always && reason.startsWith('not put to the judge') ? '' : reason
}

/** The UI kit's ConfirmDialog, where Enter and Space answer what holds the focus: Cancel cancels, Allow allows,
 *  a scroll area scrolls. The dialog itself confirms on both keys from anywhere in it (Hermes v1.0.7,
 *  confirm-dialog.tsx). React hands the dialog's events to this wrapper although it is drawn elsewhere; stopped
 *  here they never reach that handler, and the browser's own click or scroll still follows. */
function AskFirst(props) {
  return jsx('span', {
    style: { display: 'contents' }, // no box: it takes no place and no gap in the page
    onKeyDownCapture: event => {
      if ((event.key !== 'Enter' && event.key !== ' ') || !event.target.closest('button, [tabindex="0"]')) return
      event.stopPropagation()
      // A held Enter: Cancel gives the focus back to what opened the dialog, which opens it again on its yes.
      if (event.repeat && event.target.closest('button')) event.preventDefault()
    },
    children: jsx(ConfirmDialog, props)
  })
}

/** The Allow dialog's text: which session asks, and what the yes is for, as whole as the backend sent it. That
 *  stands in an element of its own, since the dialog's own text drops the spaces at the start of a line; it scrolls
 *  by itself, so that the hint and the buttons stay in view together. */
function WhatIsAsked({ p, who }) {
  const { tool_name: tool, tool_input: input } = p
  const { main, others } = inputParts(tool, input)
  const isPlan = tool === PLAN_TOOL
  const isCut = cutText(tool, input) !== null
  const box = useRef(null)
  const [scrolls, setScrolls] = useState(false) // whether not all of the text is in view
  useLayoutEffect(() => {
    const el = box.current
    if (!el) return undefined
    const look = () => setScrolls(el.scrollHeight > el.clientHeight + 1)
    look()
    if (typeof ResizeObserver === 'undefined') return undefined
    const watch = new ResizeObserver(look)
    watch.observe(el)
    return () => watch.disconnect()
  }, [p])
  return jsxs('span', {
    className: 'flex min-w-0 flex-col gap-3',
    children: [
      jsx('span', { className: 'break-words', children: isPlan ? `${who} asks to go ahead with its plan:` : `${who} asks to run ${text(tool)} with:` }),
      isCut ? jsx(CutNotice, { tool }) : null,
      scrolls ? jsx('span', { children: 'This is long: scroll to read on.' }) : null,
      jsx('span', {
        ref: box,
        tabIndex: 0, // so that the arrow keys scroll it
        className: `block overflow-y-auto text-left ${isPlan ? TEXT : CODE} ${FOCUS}`, // a narrow dialog centres its text
        style: { maxHeight: '40vh' },
        children: isPlan || isCut ? `${main}${others ? `\n\n${others}` : ''}` : inputText(input)
      })
    ]
  })
}

// The first request is in view with its buttons, whatever its length: a request is never higher than
// REQUEST_HEIGHT, its content scrolls inside it, and the list shows a little of the next one.
const REQUEST_HEIGHT = 'max(40vh, 18rem)'
const REQUESTS_HEIGHT = 'max(44vh, 20rem)'
const DETAILS_HEIGHT = 'max(28vh, 10rem)' // of the content; it gives way when the buttons need the room

/** One open request with its own text field. A question of the session (AskUserQuestion) is not allowed
 *  but answered: the answer goes out as Deny with it as the message, as claude_inbox answer requires (k55);
 *  any other request has Allow (asks first) and Deny, which takes the field as its message when it has a word.
 *  `held`: the list has just changed, so Deny and Answer do nothing yet. They only look disabled: a button that is
 *  loses the keyboard focus. */
function RequestItem({ p, place, busy, held, onAllow, onDeny }) {
  const [words, setWords] = useState('')
  const asks = p.tool_name === ASK_TOOL
  const reason = reasonOf(p)
  const blank = !words.trim()
  const details = useRef(null)
  const [scrolls, setScrolls] = useState(false) // whether not all of the details is in view
  useLayoutEffect(() => {
    const el = details.current
    if (!el) return undefined
    const look = () => setScrolls(el.scrollHeight > el.clientHeight + 1)
    look()
    if (typeof ResizeObserver === 'undefined') return undefined
    const watch = new ResizeObserver(look)
    watch.observe(el)
    return () => watch.disconnect()
  }, [p])
  const hold = held ? { 'aria-disabled': true, className: 'cursor-default opacity-50' } : {}
  const field = jsx(Textarea, {
    'aria-label': asks ? 'Your answer' : 'Why not (optional, goes with Deny)',
    className: 'min-h-9 flex-1',
    style: { ...GROWS, minWidth: '12rem', maxHeight: '6rem' },
    value: words,
    onChange: event => setWords(event.target.value),
    placeholder: asks ? 'Your answer' : 'Why not (optional)',
    rows: 1
  })
  return jsxs('li', {
    className: 'flex min-w-0 shrink-0 flex-col gap-3 px-4 py-4',
    style: { ...RAISED_BLOCK, maxHeight: REQUEST_HEIGHT },
    children: [
      jsxs('div', {
        className: 'flex min-w-0 shrink-0 items-baseline justify-between gap-3',
        children: [
          jsx(BlockTitle, { children: titleOf(p) }),
          place ? jsx('span', { className: `shrink-0 ${QUIET}`, children: place }) : null
        ]
      }),
      jsxs('div', {
        ref: details,
        role: 'group',
        'aria-label': `${titleOf(p)} Details`,
        tabIndex: 0, // so that the arrow keys scroll it
        className: `flex min-w-0 flex-col gap-2 overflow-y-auto ${FOCUS}`,
        style: { minHeight: '3rem', maxHeight: DETAILS_HEIGHT },
        children: [
          reason ? jsx('p', { className: `${TEXT} text-muted-foreground`, children: reason }) : null,
          asks && cutText(p.tool_name, p.tool_input) === null
            ? jsx('div', { className: TEXT, children: questionText(p.tool_input) })
            : jsx(RequestedInput, { tool: p.tool_name, input: p.tool_input })
        ]
      }),
      // Scrollbars may be hidden, and the cut may fall between two lines.
      scrolls ? jsx('p', { className: `shrink-0 ${QUIET}`, children: `There is more: scroll to read ${cutText(p.tool_name, p.tool_input) === null ? 'all of it' : 'on'}.` }) : null,
      jsxs('div', {
        className: 'flex min-w-0 shrink-0 flex-wrap items-end gap-2',
        children: asks
          ? [field, jsx(Button, { ...hold, disabled: busy || blank, onClick: () => !blank && onDeny(words), children: 'Answer' }, 'answer')]
          : [
              jsx(Button, { disabled: busy, onClick: onAllow, children: 'Allow…' }, 'allow'),
              jsx(Button, { ...hold, variant: 'outline', disabled: busy, onClick: () => onDeny(words), children: 'Deny' }, 'deny'),
              field
            ]
      })
    ]
  })
}

/** `POST /answer` says in a 200 too that nothing was answered (`not_pending`): anything but "ok" is an error.
 *  The note of a `not_pending` is written for the model, so the page says it in its own words. */
function answered(data) {
  const result = data !== null && typeof data === 'object' ? data : {}
  if (result.status === 'ok') return
  const said = result.status === 'not_pending' ? '' : text(result.error || result.note)
  throw new Error(said || 'This request is no longer waiting.')
}

/** The hold on Deny and Answer after something moved: `moved()` starts it, `isHeld()` says whether it is on. */
function useHold(ctx) {
  const movedAt = useRef(null) // when something moved last, until the hold is over
  const endHold = useRef(() => {}) // cancels the timer that ends it
  const [, draw] = useState(0)
  useEffect(() => () => endHold.current(), [])
  return {
    isHeld: () => {
      const passed = movedAt.current === null ? MOVED_MS : Date.now() - movedAt.current
      return passed >= 0 && passed < MOVED_MS // below 0: the clock was set back
    },
    moved: () => {
      movedAt.current = Date.now()
      endHold.current()
      endHold.current = ctx.setTimeout(() => {
        movedAt.current = null
        draw(n => n + 1)
      }, MOVED_MS)
      draw(n => n + 1)
    }
  }
}

/** The open permission requests of an own session, with Allow (asks first) and Deny. `stamp` changes when the backend
 *  knows of another request, so the list is read again. `shared`: the hold of a view with several of these lists,
 *  where each one that changes moves the others. */
function Requests({ ctx, host, id, session, stamp = '', shared = null }) {
  const [list, setList] = useState([])
  const [readError, setReadError] = useState(null) // of the last read: gone with the next good one
  const [error, setError] = useState(null) // of the last answer: stays until the next action
  const [allowing, setAllowing] = useState(null) // the request the Allow dialog is for
  const [answering, setAnswering] = useState(null) // request_id of a Deny in flight
  const reader = useRef(null)
  const sig = signature(session) + stamp
  const seen = useRef(sig)
  const ids = useRef(null) // the requests shown, in order; null before the first answer
  const own = useHold(ctx)
  const { isHeld, moved } = shared ?? own
  const show = next => {
    const now = next.map(p => p.request_id)
    const before = ids.current
    ids.current = now
    if (before === null ? shared && now.length : before.length !== now.length || before.some((v, i) => v !== now[i])) moved()
    setList(next)
  }

  useEffect(() => {
    const r = { gone: false, pending: false, again: false }
    const ask = () => {
      if (r.gone) return
      if (r.pending) {
        r.again = true // the answer that is out may predate the change
        return
      }
      r.pending = true
      ctx
        .rest('/permissions')
        .then(
          data => {
            if (r.gone || data === null || typeof data !== 'object' || !Array.isArray(data.permissions)) return
            const mine = data.permissions.filter(p => isRequest(p) && p.host === host && p.session === id)
            setReadError(null)
            show(mine.filter((p, i) => mine.findIndex(o => o.request_id === p.request_id) === i))
          },
          err => {
            if (!r.gone) setReadError(errorText(err))
          }
        )
        .finally(() => {
          r.pending = false
          if (r.again && !r.gone) {
            r.again = false
            ask()
          }
        })
    }
    r.ask = ask
    reader.current = r
    ask()
    return () => {
      r.gone = true
      reader.current = null
    }
  }, [ctx, host, id])

  useEffect(() => {
    if (seen.current === sig) return
    seen.current = sig
    if (reader.current) reader.current.ask()
  }, [sig])

  const again = () => {
    if (reader.current) reader.current.ask()
  }
  /** Sends an answer. The list is read again after every result, also one that says it no longer waits. */
  const answer = body =>
    ctx.rest('/answer', { method: 'POST', body }).then(data => {
      again()
      answered(data)
    })
  // `message` (as typed) goes along only when it has a word in it: the answer to a question, or why not.
  const deny = (p, message) => {
    if (answering !== null || isHeld()) return
    setAnswering(p.request_id)
    setError(null)
    const body = { request_id: p.request_id, decision: 'deny' }
    if (typeof message === 'string' && message.trim()) body.message = message
    answer(body)
      .catch(err => {
        if (reader.current) setError(errorText(err))
      })
      .finally(() => {
        if (reader.current) setAnswering(null)
      })
  }

  if (!list.length && !readError && !error && !allowing) return null
  return jsxs('section', {
    'aria-label': 'Permission requests',
    className: 'flex min-w-0 flex-col gap-3',
    children: [
      error ? jsx('p', { role: 'alert', className: FAILURE, children: error }) : null,
      readError ? jsx('p', { role: 'alert', className: FAILURE, children: readError }) : null,
      list.length
        ? jsx('ul', {
            className: 'flex min-w-0 flex-col gap-3 overflow-y-auto',
            style: { maxHeight: REQUESTS_HEIGHT },
            children: list.map((p, i) =>
              jsx(
                RequestItem,
                {
                  p,
                  place: list.length > 1 ? `${i + 1} of ${list.length}` : null,
                  busy: answering !== null,
                  held: isHeld(),
                  onAllow: () => {
                    setError(null)
                    setAllowing(p)
                  },
                  onDeny: message => deny(p, message)
                },
                p.request_id
              )
            )
          })
        : null,
      allowing
        ? jsx(AskFirst, {
            open: true,
            onClose: () => setAllowing(null),
            onConfirm: () => answer({ request_id: allowing.request_id, decision: 'allow', confirm: true }).catch(inPlainWords),
            title: titleOf(allowing),
            description: jsx(WhatIsAsked, { p: allowing, who: `Session ${id} on ${host}` }),
            confirmLabel: 'Allow',
            busyLabel: 'Allowing…'
          })
        : null
    ]
  })
}

/** Stop, behind the UI kit's confirmation dialog: only its yes posts. */
function StopControl({ ctx, host, id, name, folder }) {
  const [asking, setAsking] = useState(false)
  return jsxs('span', {
    children: [
      jsx(Button, { variant: 'destructiveOutline', onClick: () => setAsking(true), children: 'Stop session' }),
      jsx(AskFirst, {
        open: asking,
        onClose: () => setAsking(false),
        onConfirm: () => ctx.rest('/stop', { method: 'POST', body: { host, session: id, confirm: true } }).catch(inPlainWords),
        title: 'Stop this Claude session?',
        description:
          `Session ${id}${name ? ` (${name})` : ''} on ${host}\nFolder: ${folder || 'unknown'}\n\n` +
          'claude stop ends it; the conversation stays and can go on with claude --resume.',
        confirmLabel: 'Stop',
        busyLabel: 'Stopping…',
        destructive: true
      })
    ]
  })
}

/** Whether a session waits on someone at its own terminal: followed or foreign, and blocked (k110). */
function waitsElsewhere(session) {
  return !!session && (session.tracking === 'followed' || session.tracking === 'foreign') && session.state === 'blocked'
}

/** The command that leads into a waiting followed or foreign session, with Copy and the terminal hint. */
function AttachCommand({ ctx, host, id, session }) {
  const [got, setGot] = useState({ command: null, error: null })
  const [copied, setCopied] = useState(null) // null: no click yet; true: copied; false: copy it by hand
  const alive = useRef(true)

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])

  useEffect(() => {
    let gone = false
    ctx.rest(`/attach?host=${encodeURIComponent(host)}&session=${encodeURIComponent(id)}`).then(
      data => {
        if (gone) return
        const command = data !== null && typeof data === 'object' ? data.command : null
        setGot(
          typeof command === 'string' && command
            ? { command, error: null }
            : { command: null, error: 'The backend sent no command for this session.' }
        )
      },
      err => {
        if (!gone) setGot({ command: null, error: errorText(err) })
      }
    )
    return () => {
      gone = true
    }
  }, [ctx, host, id])

  const copy = () => {
    const command = got.command
    if (!command) return
    let written
    try {
      written = ctx.os.writeClipboard(command)
    } catch (err) {
      written = Promise.reject(err)
    }
    Promise.resolve(written).then(
      ok => {
        if (alive.current) setCopied(ok === true)
      },
      () => {
        if (alive.current) setCopied(false)
      }
    )
  }

  const what = waitsFor(session)
  const { command, error } = got
  return jsxs('section', {
    className: 'flex min-w-0 flex-col gap-3 px-4 py-4',
    style: RAISED_BLOCK,
    children: [
      jsxs('div', {
        className: 'flex min-w-0 flex-col gap-1',
        children: [
          jsx(BlockTitle, { children: 'Waiting at its own terminal' }),
          jsx('p', {
            className: `${TEXT} text-muted-foreground`,
            children: what
              ? `It waits for ${what}. Only its own terminal can give that; open it there:`
              : 'It is blocked and does not say why. Its own terminal shows more. Open it there:'
          })
        ]
      }),
      error ? jsx('p', { role: 'alert', className: FAILURE, children: error }) : null,
      !command && !error ? jsx(Loader, { className: 'size-10', label: 'Building the command' }) : null,
      command
        ? jsx('code', {
            className: 'block select-all break-all px-3.5 py-3 font-mono text-xs leading-relaxed',
            style: { background: SUNK, borderRadius: RADIUS },
            children: command
          })
        : null,
      command
        ? jsxs('div', {
            className: 'flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2',
            children: [
              jsx(Button, { variant: 'outline', onClick: copy, children: 'Copy' }),
              jsx('span', { className: QUIET, children: 'Ctrl+` opens the terminal; paste it there.' }),
              copied === null
                ? null
                : jsx('span', {
                    role: 'status',
                    className: copied ? QUIET : 'text-xs text-destructive',
                    children: copied ? 'Copied' : 'The clipboard is not available here: select the command and take it by hand.'
                  })
            ]
          })
        : null
    ]
  })
}

// --- the pages ---------------------------------------------------------------------------------

/** A part of the session view that stays in place, on the conversation's column. */
function Band({ className, children }) {
  return jsx('div', {
    className: 'shrink-0 overflow-hidden',
    style: GUTTER,
    children: jsxs('div', { className, style: MIDDLE, children })
  })
}

/** One session: header and message box stay, the conversation between them scrolls. */
function SessionPage({ ctx, open, session, stamp, since, onBack }) {
  const back = useRef(null)
  useEffect(() => back.current.focus(), []) // the row that held the focus is gone
  const shown = session || open
  const at = { ctx, host: open.host, id: open.id }
  const ago = session && typeof session.ageS === 'number' ? `${age(session.ageS + since)} ago` : ''
  // "Started by Hermes 18 min ago"; "Followed by Hermes" says nothing of the start, so "started" is added.
  const started = !ago ? '' : session.tracking === 'own' ? ` ${ago}` : ` · started ${ago}`
  const folder = text((session && session.folder) || open.folder)
  const about = jsxs('span', {
    className: 'flex min-w-0 flex-wrap items-center gap-x-4 gap-y-1.5 pt-1',
    children: [
      jsx(StateMark, { state: session ? stateOf(session) : { word: 'No longer listed', tone: 'muted' } }),
      jsx('span', { className: `min-w-0 truncate ${QUIET}`, title: open.host, children: open.host }),
      folder ? jsx('span', { className: `min-w-0 truncate font-mono ${QUIET}`, children: shortFolder(folder) }) : null,
      session ? jsx('span', { className: QUIET, children: `${ownerOf(session)}${started}` }) : null,
      jsx('span', { className: `font-mono ${QUIET}`, children: open.id })
    ]
  })
  const request = waitsElsewhere(session)
    ? jsx('div', {
        className: 'min-w-0 overflow-y-auto',
        style: { maxHeight: '45vh' },
        children: jsx(AttachCommand, { ...at, session })
      })
    : session && session.tracking === 'own'
      ? jsx(Requests, { ...at, session, stamp })
      : null
  return jsxs(Surface, {
    className: 'flex flex-col overflow-y-auto',
    children: [
      jsxs(Band, {
        className: 'pt-4',
        children: [
          jsx(Button, { ref: back, variant: 'link', size: 'inline', onClick: onBack, children: 'All sessions' }),
          jsx('div', {
            className: 'pt-3',
            style: { borderBottom: HAIRLINE },
            children: jsx(PanelHeader, {
              title: jsx('span', {
                // The room below keeps the last line's descenders out of the cut.
                style: { ...clamp(2), whiteSpace: 'normal', overflowWrap: 'anywhere', paddingBottom: '0.12em' },
                children: text(shown.name || shown.id)
              }),
              subtitle: about,
              actions: jsx(StopControl, { ...at, name: text(shown.name), folder })
            })
          })
        ]
      }),
      jsx(Conversation, { ...at, session }),
      jsxs(Band, {
        className: 'flex flex-col gap-3 pb-4 pt-1',
        children: [
          request,
          jsx(SendBox, at)
        ]
      })
    ]
  })
}

function SessionsPage({ ctx, feed, title }) {
  const { data, error, since } = useFeed(feed, true)
  const [filter, setFilter] = useState('all')
  const [open, setOpen] = useState(feed.wanted) // { host, id, name, folder } of the session shown, or null
  const [cameFrom, setCameFrom] = useState(null) // `open` of the session shown before
  // A session chosen in the column, also while the page is already there.
  useEffect(() => {
    const wanted = feed.wanted()
    if (!wanted) return
    feed.want(null)
    setOpen(wanted)
  })

  if (open) {
    return jsx(
      SessionPage,
      {
        ctx,
        open,
        session: findSession(data, open.host, open.id),
        stamp: stampOf(requestsOf(data, open.host, open.id)),
        since,
        onBack: () => {
          setCameFrom(open)
          setOpen(null)
        }
      },
      `${open.host}\n${open.id}`
    )
  }
  return jsx(Overview, {
    title: title(),
    data,
    error,
    since,
    filter,
    cameFrom,
    onFilter: setFilter,
    onOpen: (host, s) => setOpen(toOpen(host, s))
  })
}

// --- beside the chat ---------------------------------------------------------------------------

/** What the column shows, `{ host, session, state, requests }` each: who waits for an approval or an answer, what
 *  needs the reader first, and who works. An open request counts before the host's listing, which can be a minute old;
 *  one of a session the listing lacks stands for the session. */
function toWatch(data) {
  const waiting = []
  const working = []
  for (const row of data ? data.hosts : []) {
    const sessions = sessionsOf(row)
    const unlisted = requestsOf(data, row.host).filter(p => !sessions.some(s => s.id === p.session))
    for (const id of new Set(unlisted.map(p => p.session))) sessions.push({ id, tracking: 'own' })
    for (const session of sessions) {
      const requests = requestsOf(data, row.host, session.id)
      const asks = requests.every(p => p.tool_name === ASK_TOOL) ? WAITS_FOR_ANSWER : WAITS_FOR_APPROVAL
      const state = stateOf(requests.length ? { ...session, state: 'blocked', waitingFor: asks[0] } : session)
      const item = { host: row.host, session, state, requests }
      if (state.needs && (requests.length || session.state !== 'failed')) waiting.push(item)
      else if (isWorking(session)) working.push(item)
    }
  }
  return { waiting: waiting.sort((a, b) => a.state.rank - b.state.rank), working }
}

/** One session of the column: the button that opens it and, for one this Hermes started, its open requests. */
function WatchedSession({ ctx, item, waits, since, hold, onOpen }) {
  const { host, session, state, requests } = item
  // Once shown they stay, so that an open dialog or an error outlasts the request.
  const answerable = useRef(false)
  if (waits && session.tracking === 'own') answerable.current = true
  const place = `${waits && session.tracking !== 'own' ? `${ownerOf(session)} · ` : ''}${host}`
  return jsxs('div', {
    className: 'flex min-w-0 flex-col gap-2',
    children: [
      jsxs(RowButton, {
        className: `flex w-full min-w-0 cursor-pointer flex-col gap-1 px-2 py-2 text-left transition-colors hover:bg-(--ui-row-hover-background) ${FOCUS}`,
        style: { borderRadius: RADIUS },
        onClick: onOpen,
        children: [
          waits ? jsx(StateMark, { state }) : null,
          jsxs('span', {
            className: 'flex w-full min-w-0 items-baseline gap-2',
            children: [
              jsx('span', {
                className: 'min-w-0 flex-1 text-sm font-medium leading-snug',
                style: { ...clamp(2), overflowWrap: 'anywhere' },
                children: text(session.name || session.id)
              }),
              typeof session.ageS === 'number'
                ? jsx('span', { className: `shrink-0 ${QUIET}`, children: age(session.ageS + since) })
                : null
            ]
          }),
          jsx('span', { className: `w-full truncate ${QUIET}`, title: place, children: place })
        ]
      }),
      answerable.current
        ? jsx(Requests, { ctx, host, id: session.id, session, stamp: stampOf(requests), shared: hold })
        : null
    ]
  })
}

/** The column beside the chat. */
function Column({ ctx, feed, onHide }) {
  const { data, error, since } = useFeed(feed, false)
  const hold = useHold(ctx)
  const { waiting, working } = toWatch(data)
  const keyOf = item => `${item.host}\n${item.session.id}`
  // Another session on top moves every Deny below it.
  const order = waiting.map(keyOf).join('\n\n')
  const seen = useRef(order)
  useLayoutEffect(() => {
    if (seen.current === order) return
    seen.current = order
    hold.moved()
  }, [order])
  const rows = (items, waits) =>
    items.map(item =>
      jsx(
        WatchedSession,
        {
          ctx,
          item,
          waits,
          since,
          hold,
          onOpen: () => {
            feed.want(toOpen(item.host, item.session))
            app.navigate(PATH)
          }
        },
        keyOf(item)
      )
    )
  const silent = data ? data.hosts.filter(row => row.reachable === false) : []
  return jsxs('section', {
    'aria-label': NAME,
    className: 'flex h-full min-h-0 min-w-0 flex-col',
    style: SURFACES,
    children: [
      jsxs('div', {
        className: 'flex shrink-0 items-start justify-between gap-2 px-4 py-2',
        children: [
          jsx('h2', { className: 'min-w-0 text-sm font-semibold', children: summaryOf(data, error, waiting, working) }),
          jsx(Button, {
            variant: 'ghost',
            size: 'icon-xs',
            className: 'shrink-0',
            'aria-label': 'Hide this column',
            title: 'Hide this column. The status bar and the command palette bring it back.',
            onClick: onHide,
            children: jsx(Codicon, { name: 'close', size: '0.875rem' })
          })
        ]
      }),
      jsxs('div', {
        className: 'flex min-h-0 min-w-0 flex-1 flex-col gap-2 overflow-y-auto px-2 pb-4',
        children: [
          // One list, so that a session that goes on working keeps its dialog and its error.
          ...rows(waiting, true),
          working.length
            ? jsx('h3', { className: 'px-2 pt-2 text-sm font-semibold', children: `Working ${working.length}` }, 'working')
            : null,
          ...rows(working, false),
          ...silent.map(row =>
            jsx(
              'p',
              { className: `px-2 pt-2 ${QUIET}`, style: { overflowWrap: 'anywhere' }, children: `${text(row.host)} does not answer.` },
              `silent:${row.host}`
            )
          ),
          error ? jsx('p', { className: `px-2 pt-2 ${FAILURE}`, children: data ? `Not up to date: ${error}` : error }, 'error') : null
        ]
      })
    ]
  })
}

/** The column's first line; without anything to show it is the only one. */
function summaryOf(data, error, waiting, working) {
  if (!data) return error ? 'The hosts could not be asked.' : 'Asking the hosts…'
  if (!data.hosts.length) return 'No hosts yet.'
  if (waiting.length) return `Needs you ${waiting.length}`
  return working.length ? 'Nothing waits for you.' : 'No session waits or works.'
}

/** The status bar item: how many sessions wait. It stays without any, as the way back to a hidden column. */
function StatusItem({ feed, onReveal }) {
  const { data } = useFeed(feed, false)
  const count = toWatch(data).waiting.length
  const label = count ? `${count} Claude Code ${count === 1 ? 'session waits' : 'sessions wait'} for you` : 'No Claude Code session waits for you'
  return jsx(Tip, {
    label,
    children: jsxs('button', {
      type: 'button',
      'aria-label': label,
      className:
        'inline-flex h-full items-center gap-1 px-1.5 text-[0.6875rem] text-(--ui-text-tertiary) transition-colors hover:bg-(--chrome-action-hover) hover:text-foreground',
      onClick: onReveal,
      children: [
        jsx(Codicon, { name: ICON, size: '0.7rem' }),
        count ? jsx('span', { className: 'font-medium text-ds-warning', children: `${count} waiting` }) : null
      ]
    })
  })
}

/** Adds the column unless the reader has hidden it; returns what hides it and what shows it again. Only an explicit
 *  click runs `reveal`, and nothing here takes back a place or a size the reader gave the column. */
function addColumn(ctx, feed) {
  let remove = null
  const hide = () => {
    ctx.storage.set(HIDDEN_KEY, true)
    remove?.()
    remove = null
  }
  const add = () => {
    remove ??= ctx.register({
      id: COLUMN,
      area: 'panes',
      title: 'Claude Code',
      data: {
        // Not 'right': that is the app's right sidebar, which hides all its panes together and starts hidden.
        placement: 'main',
        dock: { pane: 'workspace', pos: 'right' },
        width: '300px',
        minWidth: '240px',
        maxWidth: '480px',
        uncloseable: true
      },
      render: () => jsx(Column, { ctx, feed, onHide: hide })
    })
  }
  if (ctx.storage.get(HIDDEN_KEY, false) !== true) add()
  return () => {
    ctx.storage.remove(HIDDEN_KEY)
    add()
    if (typeof app.revealPane === 'function') app.revealPane(`${ID}:${COLUMN}`)
    else app.navigate(PATH)
  }
}

export default {
  id: ID,
  name: NAME, // what Desktop shows for the plugin (runtime-loader.ts:476)
  register(ctx) {
    // The page's name comes from the setting with each answer. The last one is kept, so the sidebar has it at the
    // next start before the backend answers; a new one replaces the sidebar entry (same id, contrib/registry.ts).
    let name = text(ctx.storage.get(TITLE_KEY, NAME)).trim() || NAME
    const nav = () => ({ id: 'nav', area: SIDEBAR_NAV_AREA, data: { path: PATH, label: name, codicon: ICON } })
    const feed = createFeed(ctx, title => {
      if (title === name) return
      name = title
      ctx.storage.set(TITLE_KEY, name)
      ctx.register(nav())
    })
    ctx.onDispose(feed.stop)
    const reveal = addColumn(ctx, feed)
    ctx.registerMany([
      { id: 'page', area: ROUTES_AREA, data: { path: PATH }, render: () => jsx(SessionsPage, { ctx, feed, title: () => name }) },
      nav(),
      { id: 'waiting', area: 'statusBar.right', order: 90, render: () => jsx(StatusItem, { feed, onReveal: reveal }) },
      {
        id: 'show-column',
        area: 'palette',
        data: { id: `${ID}.show-column`, label: 'Show the Claude Code column', keywords: ['claude', 'sessions', 'waiting'], run: reveal }
      }
    ])
  }
}
