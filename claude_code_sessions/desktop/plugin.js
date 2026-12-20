// Claude sessions: one page in Hermes Desktop and the Webapp with every Claude Code session on every
// registered host (card k106, docs/architecture.md 6.9; SDK at the pin: docs/hermes-interfaces.md 8f.6).
//
// Loaded uncompiled by Desktop's plugin loader: imports only '@hermes/plugin-sdk', 'react' and
// 'react/jsx-runtime', no JSX syntax, no colours of its own (the UI kit's tones and theme classes).
//
// Nothing runs until the page is open: `register` only adds the page and its sidebar entry. The
// mounted page opens `ctx.socket('/events')` (the backend pushes the whole overview once, then on
// every change, and repeats the latest one after 10 s without a frame) and asks `ctx.rest('/overview')`
// at once and then on a 15 s tick whenever no frame came in the last 30 s, because a socket is a no-op
// on an OAuth remote and can drop for good; a frame quiets it again. Unmounting lets go of the socket
// and every timer; the backend stops asking the hosts when nobody looks.
//
// A click on a session opens its conversation in the page (card k108): `ctx.rest('/transcript?…')` once,
// then only what came after the mark of the last good answer, every 5 s while the session works and at
// once when an overview frame shows it changed; one question at a time. Nothing is read without an open
// conversation; back and unmounting end every read and timer of it.
//
// The conversation view is also where the human works in the session (card k109): a text box whose Send
// posts `ctx.rest('/send')` (the backend sends it as the user's own words); Stop opens the UI kit's
// ConfirmDialog naming the session's id, name and folder, and only its yes posts `/stop` with
// `confirm: true`. For a session this Hermes started (`tracking: 'own'`) the view reads its open
// permission requests (`/permissions`, on opening and when a frame shows the session changed) and
// offers Allow (through a ConfirmDialog showing tool and input) and Deny; followed and foreign sessions
// get no answer controls, their requests stay with their starter (k46). Nothing is posted without a click.
//
// A followed or foreign session that is blocked waits on someone at its own terminal (card k110): its view
// asks `ctx.rest('/attach?…')` once for the command that leads into it (`ssh -t <alias> -- … claude attach
// <id>`, quoted by the backend for the shell of its machine) and shows it as text with a Copy button
// (`ctx.os.writeClipboard`, nothing copied without a click) and the hint that Ctrl+` opens the terminal.
// The page opens no terminal itself. The command goes when the session stops being blocked; a new block
// asks again.
//
// Everything a session or a host reports (name, folder, state, waitingFor, errors, the transcript, a
// reply, a permission request) is content, not markup: it is rendered as React text children or plain
// string props only, never as HTML, Markdown, a link or an image.
import { Badge, Button, ConfirmDialog, ROUTES_AREA, SIDEBAR_NAV_AREA, StatusDot, Textarea } from '@hermes/plugin-sdk'
import { useEffect, useRef, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ID = 'claude_code_sessions'
const PATH = '/claude-sessions'
const POLL_MS = 15000 // the fallback's tick
const QUIET_MS = 30000 // no frame for longer than this: the socket is gone, the fallback asks
const AGE_TICK_MS = 30000 // the ages move on between frames, which come only on a change
const READ_MS = 5000 // an open conversation of a working session is read on this often
// A send waits for the reply up to 300 s in the backend (tools.REPLY_WAIT_CAP_S) after starting the messenger;
// Desktop's own request timeout (30 s) would give up first.
const SEND_TIMEOUT_MS = 360000
const ASK_TOOL = 'AskUserQuestion' // a question of the session: answered, never allowed (k55)

function isOverview(data) {
  return (
    data !== null &&
    typeof data === 'object' &&
    !Array.isArray(data) &&
    Array.isArray(data.hosts) &&
    data.hosts.every(h => h !== null && typeof h === 'object' && typeof h.host === 'string' && Array.isArray(h.sessions))
  )
}

function text(value) {
  return value === null || value === undefined ? '' : String(value)
}

function errorText(err) {
  return text(err && typeof err === 'object' && 'message' in err ? err.message : err) || 'request failed'
}

/** Seconds as a number with the unit of their largest part: "45 s", "2 min", "1 h", "3 d". */
function age(seconds) {
  const s = Math.max(0, Math.floor(seconds))
  if (s < 60) return `${s} s`
  if (s < 3600) return `${Math.floor(s / 60)} min`
  if (s < 86400) return `${Math.floor(s / 3600)} h`
  return `${Math.floor(s / 86400)} d`
}

const TRACKING = {
  own: { label: 'own', variant: 'default' },
  followed: { label: 'followed', variant: 'outline' },
  foreign: { label: 'foreign', variant: 'muted' }
}

function tone(session) {
  switch (session.state) {
    case 'blocked':
      return 'warn'
    case 'failed':
      return 'bad'
    case 'working':
      return 'good'
    case 'done':
    case 'stopped':
      return 'muted'
    default:
      return session.status === 'busy' ? 'good' : 'muted'
  }
}

function SessionRow({ session, since, onOpen }) {
  const tracking = TRACKING[session.tracking] ?? { label: text(session.tracking) || 'foreign', variant: 'muted' }
  const state = [session.state, session.status].filter(Boolean).map(text).join(' · ')
  return jsxs('li', {
    className: 'flex min-w-0 cursor-pointer flex-col gap-1 py-2',
    role: 'button',
    tabIndex: 0,
    title: 'Open the conversation',
    onClick: () => onOpen(session),
    onKeyDown: event => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault()
        onOpen(session)
      }
    },
    children: [
      jsxs('div', {
        className: 'flex min-w-0 flex-wrap items-center gap-2',
        children: [
          jsx(StatusDot, { tone: tone(session) }),
          jsx('span', { className: 'min-w-0 break-all text-sm font-medium', children: text(session.name || session.id) }),
          jsx('span', { className: 'font-mono text-xs text-muted-foreground', children: text(session.id) }),
          jsx(Badge, { variant: tracking.variant, children: tracking.label }),
          session.waitingFor ? jsx(Badge, { variant: 'warn', children: `waiting for ${text(session.waitingFor)}` }) : null
        ]
      }),
      jsxs('div', {
        className: 'flex min-w-0 flex-wrap gap-x-3 gap-y-0.5 text-xs text-muted-foreground',
        children: [
          jsx('span', { className: 'min-w-0 break-all font-mono', children: text(session.folder) }),
          session.entry ? jsx('span', { children: `entry ${text(session.entry)}` }) : null,
          state ? jsx('span', { children: state }) : null,
          typeof session.ageS === 'number' ? jsx('span', { children: age(session.ageS + since) }) : null
        ]
      })
    ]
  })
}

function HostGroup({ row, generatedAt, since, onOpen }) {
  const sessions = row.sessions.filter(s => s !== null && typeof s === 'object')
  const reachable = row.reachable !== false
  const lastGood =
    typeof row.lastGoodAt === 'number' && typeof generatedAt === 'number'
      ? `last answer ${age((generatedAt - row.lastGoodAt) / 1000 + since)} ago`
      : 'no answer yet'
  return jsxs('section', {
    className: 'flex flex-col gap-1',
    children: [
      jsxs('div', {
        className: 'flex items-center gap-2',
        children: [
          jsx(StatusDot, { tone: reachable ? 'good' : 'bad' }),
          jsx('h2', { className: 'text-sm font-semibold', children: text(row.host) }),
          reachable
            ? jsx('span', {
                className: 'text-xs text-muted-foreground',
                children: sessions.length === 1 ? '1 session' : `${sessions.length} sessions`
              })
            : jsx(Badge, { variant: 'destructive', children: 'unreachable' })
        ]
      }),
      reachable
        ? null
        : jsxs('div', {
            className: 'flex flex-col gap-0.5 text-xs',
            children: [
              jsx('span', { className: 'whitespace-pre-wrap break-words text-destructive', children: text(row.error) }),
              jsx('span', { className: 'text-muted-foreground', children: lastGood })
            ]
          }),
      reachable && sessions.length === 0
        ? jsx('div', { className: 'text-xs text-muted-foreground', children: 'No sessions.' })
        : null,
      sessions.length
        ? jsx('ul', {
            className: 'flex flex-col divide-y divide-border/50',
            children: sessions.map((s, i) => jsx(SessionRow, { session: s, since, onOpen }, `${text(s.id)}:${i}`))
          })
        : null
    ]
  })
}

/** The session `id` of host `host` in an overview, or null. */
function findSession(data, host, id) {
  const row = data ? data.hosts.find(h => h.host === host) : null
  return (row && row.sessions.find(s => s !== null && typeof s === 'object' && s.id === id)) || null
}

/** What a frame shows of a session, without its age (which moves on in every frame). */
function signature(session) {
  if (!session) return ''
  const { ageS: _age, ...shown } = session
  return JSON.stringify(shown)
}

function isWorking(session) {
  // An interactive session has no state; busy is its working.
  return !!session && (session.state === 'working' || (!session.state && session.status === 'busy'))
}

function isEntry(e) {
  return (
    e !== null &&
    typeof e === 'object' &&
    Number.isInteger(e.line) &&
    (((e.kind === 'user' || e.kind === 'assistant') && typeof e.text === 'string') ||
      (e.kind === 'tool' && typeof e.name === 'string'))
  )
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

const SPEAKER = { user: 'User', assistant: 'Claude' }

function Entry({ entry }) {
  if (entry.kind === 'tool') {
    return jsxs('li', {
      className: 'flex min-w-0 items-baseline gap-2 text-xs text-muted-foreground',
      children: [
        jsx('span', { children: 'Tool' }),
        jsx('span', { className: 'min-w-0 break-all font-mono', children: text(entry.name) })
      ]
    })
  }
  return jsxs('li', {
    className: 'flex min-w-0 flex-col gap-0.5',
    children: [
      jsx('span', { className: 'text-xs font-semibold text-muted-foreground', children: SPEAKER[entry.kind] }),
      jsx('div', { className: 'whitespace-pre-wrap break-words text-sm', children: text(entry.text) })
    ]
  })
}

/** The conversation of one session, read from its transcript and read on while it changes. */
function Conversation({ ctx, host, id, session }) {
  const [view, setView] = useState({ entries: [], error: null, loaded: false })
  const reader = useRef(null)
  const sig = signature(session)
  const seen = useRef(sig)
  const working = isWorking(session)

  useEffect(() => {
    const r = { gone: false, mark: null, pending: false, again: false }
    const ask = () => {
      if (r.gone || r.pending) return
      r.pending = true
      const from = r.mark
      const after = from === null ? '' : `&after=${from}`
      ctx
        .rest(`/transcript?host=${encodeURIComponent(host)}&session=${encodeURIComponent(id)}${after}`)
        .then(
          data => {
            if (r.gone || !isTranscript(data)) return // a malformed answer changes nothing
            r.mark = data.mark
            const fresh = from === null || data.reset === true
            setView(v => ({ entries: fresh ? data.entries : [...v.entries, ...data.entries], error: null, loaded: true }))
          },
          err => {
            if (!r.gone) setView(v => ({ ...v, error: errorText(err) }))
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
    r.tick = ask
    // A change that comes while a question is out is asked after it: the answer may predate the change.
    r.change = () => {
      if (r.pending) r.again = true
      else ask()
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
  return jsxs('div', {
    className: 'flex min-w-0 flex-col gap-3',
    children: [
      error ? jsx('div', { className: 'whitespace-pre-wrap break-words text-sm text-destructive', children: error }) : null,
      !loaded && !error ? jsx('div', { className: 'text-sm text-muted-foreground', children: 'Reading the transcript…' }) : null,
      loaded && entries.length === 0
        ? jsx('div', { className: 'text-sm text-muted-foreground', children: 'Nothing said yet.' })
        : null,
      entries.length
        ? jsx('ol', {
            className: 'flex flex-col gap-3',
            children: entries.map((e, i) => jsx(Entry, { entry: e }, `${e.line}:${i}`))
          })
        : null
    ]
  })
}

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
      jsx(Textarea, {
        value: draft,
        onChange: event => setDraft(event.target.value),
        placeholder: 'Message to this session (sent as your own words)',
        rows: 3
      }),
      jsx('div', {
        children: jsx(Button, { size: 'sm', onClick: send, disabled: busy || empty, children: busy ? 'Sending…' : 'Send' })
      }),
      shown && shown.error
        ? jsx('div', { className: 'whitespace-pre-wrap break-words text-sm text-destructive', children: shown.error })
        : null,
      shown && shown.note ? jsx('div', { className: 'whitespace-pre-wrap break-words text-sm text-muted-foreground', children: shown.note }) : null,
      shown && typeof shown.reply === 'string'
        ? jsxs('div', {
            className: 'flex min-w-0 flex-col gap-0.5',
            children: [
              jsx('span', { className: 'text-xs font-semibold text-muted-foreground', children: 'Reply' }),
              jsx('div', { className: 'whitespace-pre-wrap break-words text-sm', children: shown.reply })
            ]
          })
        : null
    ]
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

/** One open request with its own text field. A question of the session (AskUserQuestion) is not allowed
 *  but answered: the answer goes out as Deny with it as the message, as claude_inbox answer requires (k55);
 *  any other request has Allow (asks first) and Deny, which takes the field as its message when it has a word. */
function RequestItem({ p, busy, onAllow, onDeny }) {
  const [words, setWords] = useState('')
  const asks = p.tool_name === ASK_TOOL
  const blank = !words.trim()
  return jsxs('li', {
    className: 'flex min-w-0 flex-col gap-1 border-l-2 border-border pl-2',
    children: [
      jsx('span', { className: 'min-w-0 break-all font-mono text-sm font-medium', children: text(p.tool_name) }),
      jsx('div', {
        className: asks ? 'whitespace-pre-wrap break-words text-sm' : 'whitespace-pre-wrap break-words font-mono text-xs',
        children: asks ? questionText(p.tool_input) : inputText(p.tool_input)
      }),
      p.reason ? jsx('div', { className: 'whitespace-pre-wrap break-words text-xs text-muted-foreground', children: text(p.reason) }) : null,
      jsx(Textarea, {
        value: words,
        onChange: event => setWords(event.target.value),
        placeholder: asks ? 'Your answer to the session' : 'Optional: why not (goes with Deny)',
        rows: 2
      }),
      jsxs('div', {
        className: 'flex gap-2',
        children: asks
          ? [jsx(Button, { size: 'sm', disabled: busy || blank, onClick: () => !blank && onDeny(words), children: 'Answer' })]
          : [
              jsx(Button, { size: 'sm', disabled: busy, onClick: onAllow, children: 'Allow…' }),
              jsx(Button, { size: 'sm', variant: 'outline', disabled: busy, onClick: () => onDeny(words), children: 'Deny' })
            ]
      })
    ]
  })
}

/** The open permission requests of an own session, with Allow (asks first) and Deny. */
function Requests({ ctx, host, id, session }) {
  const [list, setList] = useState([])
  const [error, setError] = useState(null)
  const [allowing, setAllowing] = useState(null) // the request the Allow dialog is for
  const [answering, setAnswering] = useState(null) // request_id of a Deny in flight
  const reader = useRef(null)
  const sig = signature(session)
  const seen = useRef(sig)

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
            setList(data.permissions.filter(p => isRequest(p) && p.host === host && p.session === id))
          },
          err => {
            if (!r.gone) setError(errorText(err))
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
  // `message` (as typed) goes along only when it has a word in it: the answer to a question, or why not.
  const deny = (p, message) => {
    if (answering !== null) return
    setAnswering(p.request_id)
    setError(null)
    const body = { request_id: p.request_id, decision: 'deny' }
    if (typeof message === 'string' && message.trim()) body.message = message
    ctx
      .rest('/answer', { method: 'POST', body })
      .then(again, err => {
        if (reader.current) setError(errorText(err))
      })
      .finally(() => {
        if (reader.current) setAnswering(null)
      })
  }

  if (!list.length && !error && !allowing) return null
  return jsxs('section', {
    className: 'flex min-w-0 flex-col gap-2',
    children: [
      list.length ? jsx('h2', { className: 'text-sm font-semibold', children: 'Waiting for your permission' }) : null,
      error ? jsx('div', { className: 'whitespace-pre-wrap break-words text-sm text-destructive', children: error }) : null,
      list.length
        ? jsx('ul', {
            className: 'flex flex-col gap-2',
            children: list.map((p, i) =>
              jsx(
                RequestItem,
                { p, busy: answering !== null, onAllow: () => setAllowing(p), onDeny: message => deny(p, message) },
                `${p.request_id}:${i}`
              )
            )
          })
        : null,
      allowing
        ? jsx(ConfirmDialog, {
            open: true,
            onClose: () => setAllowing(null),
            onConfirm: () =>
              ctx
                .rest('/answer', { method: 'POST', body: { request_id: allowing.request_id, decision: 'allow', confirm: true } })
                .then(again),
            title: `Allow ${text(allowing.tool_name)}?`,
            description: `Session ${id} on ${host} asks to run ${text(allowing.tool_name)} with:\n${inputText(allowing.tool_input)}`,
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
  return jsxs('div', {
    children: [
      jsx(Button, { variant: 'destructiveOutline', size: 'xs', onClick: () => setAsking(true), children: 'Stop session' }),
      jsx(ConfirmDialog, {
        open: asking,
        onClose: () => setAsking(false),
        onConfirm: () => ctx.rest('/stop', { method: 'POST', body: { host, session: id, confirm: true } }),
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
function AttachCommand({ ctx, host, id, waitingFor }) {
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

  const { command, error } = got
  return jsxs('section', {
    className: 'flex min-w-0 flex-col gap-2',
    children: [
      jsx('h2', { className: 'text-sm font-semibold', children: 'Waiting at its own terminal' }),
      jsx('div', {
        className: 'whitespace-pre-wrap break-words text-xs text-muted-foreground',
        children: `It waits for ${text(waitingFor) || 'an answer'}, which only its own terminal can give. Open it there:`
      }),
      error ? jsx('div', { className: 'whitespace-pre-wrap break-words text-sm text-destructive', children: error }) : null,
      !command && !error ? jsx('div', { className: 'text-sm text-muted-foreground', children: 'Building the command…' }) : null,
      command ? jsx('div', { className: 'min-w-0 select-all break-all font-mono text-xs', children: command }) : null,
      command
        ? jsxs('div', {
            className: 'flex flex-wrap items-center gap-2',
            children: [
              jsx(Button, { size: 'xs', variant: 'outline', onClick: copy, children: 'Copy' }),
              copied === true ? jsx('span', { className: 'text-xs text-muted-foreground', children: 'Copied' }) : null,
              copied === false
                ? jsx('span', {
                    className: 'text-xs text-destructive',
                    children: 'The clipboard is not available here: select the command and take it by hand.'
                  })
                : null
            ]
          })
        : null,
      command
        ? jsx('div', {
            className: 'text-xs text-muted-foreground',
            children: 'Ctrl+` opens the terminal; paste it there.'
          })
        : null
    ]
  })
}

function ConversationPage({ ctx, open, session, onBack }) {
  const shown = session || open
  const state = session ? [session.state, session.status].filter(Boolean).map(text).join(' · ') : 'no longer listed'
  const key = `${open.host}\n${open.id}`
  return jsxs('div', {
    className: 'flex h-full min-h-0 flex-col gap-4 overflow-auto p-4',
    children: [
      jsx('div', {
        children: jsx(Button, { variant: 'ghost', size: 'xs', onClick: onBack, children: 'Back to all sessions' })
      }),
      jsxs('div', {
        className: 'flex min-w-0 flex-wrap items-center gap-2',
        children: [
          jsx(StatusDot, { tone: session ? tone(session) : 'muted' }),
          jsx('h1', { className: 'min-w-0 break-all text-base font-semibold', children: text(shown.name || shown.id) }),
          jsx('span', { className: 'font-mono text-xs text-muted-foreground', children: text(open.id) }),
          jsx('span', { className: 'text-xs text-muted-foreground', children: `on ${text(open.host)}` }),
          state ? jsx('span', { className: 'text-xs text-muted-foreground', children: state }) : null,
          jsx(
            StopControl,
            {
              ctx,
              host: open.host,
              id: open.id,
              name: text(shown.name),
              folder: text((session && session.folder) || open.folder)
            },
            key
          )
        ]
      }),
      waitsElsewhere(session)
        ? jsx(AttachCommand, { ctx, host: open.host, id: open.id, waitingFor: session.waitingFor }, key)
        : null,
      session && session.tracking === 'own' ? jsx(Requests, { ctx, host: open.host, id: open.id, session }, key) : null,
      jsx(Conversation, { ctx, host: open.host, id: open.id, session }, key),
      jsx(SendBox, { ctx, host: open.host, id: open.id }, key)
    ]
  })
}

function OverviewPage({ ctx }) {
  const [view, setView] = useState({ data: null, error: null, at: 0 })
  const [, setTick] = useState(0)
  const [open, setOpen] = useState(null) // { host, id, name, folder } of the conversation shown, or null

  useEffect(() => {
    let gone = false
    let frames = 0 // valid frames so far
    let lastFrame = 0 // Date.now() of the last valid frame
    const take = data => {
      if (gone || !isOverview(data)) return false
      setView({ data, error: null, at: Date.now() })
      return true
    }
    const poll = () => {
      if (frames && Date.now() - lastFrame <= QUIET_MS) return // the socket carries the page
      const seen = frames
      ctx.rest('/overview').then(
        data => {
          if (frames === seen) take(data) // a frame since is newer
        },
        err => {
          if (!gone && frames === seen) setView(v => ({ ...v, error: errorText(err) }))
        }
      )
    }
    const stopPolling = ctx.setInterval(poll, POLL_MS)
    const closeSocket = ctx.socket('/events', data => {
      if (take(data)) {
        frames += 1
        lastFrame = Date.now()
      }
    })
    const stopTick = ctx.setInterval(() => setTick(n => n + 1), AGE_TICK_MS)
    poll()
    return () => {
      gone = true
      closeSocket()
      stopPolling()
      stopTick()
    }
  }, [ctx])

  const { data, error } = view
  if (open) {
    return jsx(ConversationPage, { ctx, open, session: findSession(data, open.host, open.id), onBack: () => setOpen(null) })
  }
  const since = data ? Math.max(0, Math.floor((Date.now() - view.at) / 1000)) : 0
  return jsxs('div', {
    className: 'flex h-full min-h-0 flex-col gap-4 overflow-auto p-4',
    children: [
      jsx('h1', { className: 'text-base font-semibold', children: 'Claude sessions' }),
      error ? jsx('div', { className: 'whitespace-pre-wrap break-words text-sm text-destructive', children: error }) : null,
      !data && !error ? jsx('div', { className: 'text-sm text-muted-foreground', children: 'Asking the hosts…' }) : null,
      data && data.hosts.length === 0
        ? jsx('div', {
            className: 'text-sm text-muted-foreground',
            children: 'No hosts registered yet; add one with claude_hosts add.'
          })
        : null,
      data
        ? data.hosts.map((row, i) =>
            jsx(
              HostGroup,
              {
                row,
                generatedAt: data.generatedAt,
                since,
                onOpen: s =>
                  setOpen({ host: text(row.host), id: text(s.id), name: s.name ? text(s.name) : null, folder: text(s.folder) })
              },
              `${row.host}:${i}`
            )
          )
        : null
    ]
  })
}

export default {
  id: ID,
  register(ctx) {
    ctx.registerMany([
      { id: 'page', area: ROUTES_AREA, data: { path: PATH }, render: () => jsx(OverviewPage, { ctx }) },
      { id: 'nav', area: SIDEBAR_NAV_AREA, data: { path: PATH, label: 'Claude sessions', codicon: 'server-process' } }
    ])
  }
}
