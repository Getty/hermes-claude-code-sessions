// What a generated fake of '@hermes/plugin-sdk' builds on (see harness.mjs `fakeSdkSource`). Not the SDK:
// the real exports are listed in apps/desktop/src/sdk/index.ts of the pin, and the harness refuses a name
// the plugin imports that is not in that file. Area constants come from the pin's sources, never from here.
import { jsx, jsxs, useEffect, useRef, useState } from './fake-react.mjs'

/** A UI-kit component: renders as a host node whose type is the component's name, props kept. */
export function component(name) {
  const fn = props => jsx(name, props)
  Object.defineProperty(fn, 'name', { value: name })
  return fn
}

// The UI-kit parts whose behaviour a test reads, built like the pin's own (apps/desktop/src/components/ui/*.tsx,
// app/overlays/panel.tsx): the same native elements, roles and ARIA attributes, the same prop names. A prop the
// pin's part does not take throws, so the page cannot rely on something that would be dropped on the screen.
// Class names and the SVG of icons and loaders are left out.
function part(name, allowed, render) {
  const fn = props => {
    const unknown = Object.keys(props).filter(k => !allowed.includes(k) && !/^(aria-|data-)/.test(k))
    if (unknown.length) {
      throw new Error(`<${name}> of the pin takes no prop ${unknown.join(', ')}`)
    }
    return render(props)
  }
  Object.defineProperty(fn, 'name', { value: name })
  return fn
}

const DOM_PROPS = ['id', 'className', 'style', 'title', 'role', 'tabIndex', 'children', 'ref', 'onClick', 'onKeyDown', 'onScroll', 'hidden']
const slot = (tag, name, props) => jsx(tag, { 'data-slot': name, ...props })

/** Which shell the dialog renders in: the pin's `usePortalShell()`. A test that sets it sets it back. */
export const shell = { portal: false }

// components/ui/confirm-dialog.tsx: a node `ConfirmDialog` with its props, and while it is open the content
// with the description, the children, the footer's Cancel and Confirm buttons (disabled while busy:
// confirming, or done and about to close) and, in the classic shell, the corner X of DialogContent. A keydown
// of Enter or Space that reaches the content from anywhere inside it prevents the default and confirms,
// unless the dialog is busy or `safeDefault` (portal shell and destructive) holds. Escape closes unless busy;
// Radix listens for it on the document in the capture phase, so no handler inside the dialog can stop it.
// A test sends a key with `press` (page.mjs). `secondaryAction` is not rendered.
function ConfirmDialogPart(props) {
  const { open, onClose, onConfirm, description, children, dismissOnConfirm = false, destructive = false } = props
  const { confirmLabel = 'Confirm', cancelLabel = 'Cancel', busyLabel = 'Loading…', doneLabel = 'Done' } = props
  const safeDefault = shell.portal && destructive
  const [status, setStatus] = useState('idle')
  const [error, setError] = useState(null)
  const live = useRef({ status: 'idle', timer: null, unmounted: false })
  const to = next => {
    live.current.status = next // the next key may come before the next render
    setStatus(next)
  }
  useEffect(() => {
    if (open) {
      to('idle')
      setError(null)
    }
  }, [open])
  useEffect(() => {
    live.current.unmounted = false
    return () => {
      live.current.unmounted = true
      clearTimeout(live.current.timer)
    }
  }, [])
  const busy = () => live.current.status !== 'idle'
  async function run() {
    if (busy()) return
    setError(null)
    if (!dismissOnConfirm) to('saving')
    try {
      await onConfirm()
      if (live.current.unmounted) return
      if (dismissOnConfirm) return onClose()
      to('done')
      live.current.timer = setTimeout(onClose, 600)
    } catch (err) {
      to('idle')
      setError(err instanceof Error ? err.message : 'Something went wrong')
    }
  }
  const onKeyDown = event => {
    if ((event.key === 'Enter' || event.key === ' ') && !busy() && !safeDefault) {
      event.preventDefault()
      void run()
    }
  }
  const dismiss = () => {
    if (!busy()) onClose()
  }
  const onKeyDownCapture = event => {
    if (event.key === 'Escape' && !event.defaultPrevented) {
      event.preventDefault()
      dismiss()
    }
  }
  const button = (name, onClick, text) =>
    jsx('button', { type: 'button', 'data-slot': name, disabled: status !== 'idle', onClick, children: text })
  return jsx('ConfirmDialog', {
    ...props,
    'data-status': status,
    children: open
      ? jsxs('div', { 'data-slot': 'dialog-content', onKeyDown, onKeyDownCapture, children: [
          description ? jsx('div', { 'data-slot': 'dialog-description', children: description }) : null,
          children ?? null,
          error ? jsx('span', { children: error }) : null,
          jsxs('div', { 'data-slot': 'dialog-footer', children: [
            button('dialog-cancel', onClose, cancelLabel),
            button('dialog-confirm', () => void run(), status === 'saving' ? busyLabel : status === 'done' ? doneLabel : confirmLabel)
          ] }),
          shell.portal
            ? null
            : jsx('button', { type: 'button', 'data-slot': 'dialog-close-button', 'aria-label': 'Close', onClick: dismiss })
        ] })
      : null
  })
}

export const parts = {
  ConfirmDialog: part('ConfirmDialog', ['open', 'onClose', 'onConfirm', 'title', 'description', 'children', 'confirmLabel',
    'busyLabel', 'doneLabel', 'cancelLabel', 'destructive', 'dismissOnConfirm', 'secondaryAction'],
    props => jsx(ConfirmDialogPart, props)),
  // components/ui/segmented-control.tsx
  SegmentedControl: part('SegmentedControl', ['options', 'value', 'onChange', 'className', 'disabled', 'sizing'],
    ({ options, value, onChange, className, disabled = false }) => slot('div', 'segmented-control', {
      className,
      children: options.map(({ id, label }) => jsx('button', {
        type: 'button', 'aria-pressed': value === id, disabled, onClick: () => onChange(id), children: label
      }, id))
    })),
  // components/ui/empty-state.tsx: children are not rendered there
  EmptyState: part('EmptyState', ['title', 'description', 'action', 'className'], ({ title, description, action, className }) =>
    slot('div', 'empty-state', { className, children: [
      title ? jsx('div', { children: title }) : null,
      description ? jsx('div', { children: description }) : null,
      action ? jsx('div', { children: action }) : null
    ] })),
  // components/ui/error-state.tsx
  ErrorState: part('ErrorState', ['children', 'className', 'description', 'icon', 'title'], ({ title, description, children, className }) =>
    slot('div', 'error-state', { className, children: [
      typeof title === 'string' ? jsx('h2', { children: title }) : title ?? null,
      typeof description === 'string' ? jsx('p', { children: description }) : description ?? null,
      children ? jsx('div', { children }) : null
    ] })),
  // components/ui/loader.tsx: role "status", aria-label from `label` ("Loading")
  Loader: part('Loader', ['className', 'label', 'pathSteps', 'role', 'strokeScale', 'type', 'style', 'id'],
    ({ label = 'Loading', role = 'status', className, ...rest }) =>
      slot('div', 'loader', { role, className, 'aria-label': rest['aria-label'] ?? label })),
  // components/ui/skeleton.tsx: a plain div
  Skeleton: part('Skeleton', DOM_PROPS, props => slot('div', 'skeleton', props)),
  // components/ui/disclosure-caret.tsx: an icon, no text
  DisclosureCaret: part('DisclosureCaret', ['open', 'durationMs', 'ease', 'instant', 'className', 'size', 'style'], () =>
    slot('span', 'disclosure-caret', { 'aria-hidden': true })),
  // components/ui/row-button.tsx: a real <button>, every button prop passed on
  RowButton: part('RowButton', [...DOM_PROPS, 'type', 'disabled'], ({ type = 'button', ...props }) =>
    slot('button', 'row-button', { type, ...props })),
  // app/overlays/panel.tsx (classic shell)
  PanelHeader: part('PanelHeader', ['actions', 'meta', 'subtitle', 'title', 'simplifiedTitle', 'hideInClassic'],
    ({ actions, meta, subtitle, title }) => jsxs('header', { children: [
      jsx('h2', { children: title }),
      subtitle ? jsx('p', { children: subtitle }) : null,
      meta ? jsx('span', { children: meta }) : null,
      actions ? jsx('div', { children: actions }) : null
    ] })),
  // components/ui/log-view.tsx: a div
  LogView: part('LogView', DOM_PROPS, props => slot('div', 'log-view', props)),
  // components/ui/copy-button.tsx: copies with the app's own clipboard path, NOT the plugin's ctx.os
  CopyButton: part('CopyButton', ['appearance', 'buttonSize', 'buttonVariant', 'children', 'className', 'disabled', 'errorMessage',
    'haptic', 'iconClassName', 'label', 'onCopied', 'onCopyError', 'preventDefault', 'showLabel', 'side', 'stopPropagation',
    'text', 'title'], ({ children, label = 'Copy', disabled, className }) =>
      jsx('button', { type: 'button', 'aria-label': label, disabled, className, onClick: () => undefined, children: children ?? label }))
}

/** `host` reads whatever the test put on globalThis.__hccsHost. */
export const host = new Proxy({}, { get: (_, key) => globalThis.__hccsHost?.[key] })

// The few plain helpers of the SDK a page may use. Anything else lowercase fails the load (harness.mjs).
export const helpers = {
  cn: (...parts) => parts.flat().filter(Boolean).join(' '),
  relativeTime: ts => `rel(${ts})`,
  coarseElapsed: ms => `elapsed(${ms})`,
  fmtDateTime: ts => `dt(${ts})`
}
