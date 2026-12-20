// What a generated fake of '@hermes/plugin-sdk' builds on (see harness.mjs `fakeSdkSource`). Not the SDK:
// the real exports are listed in apps/desktop/src/sdk/index.ts of the pin, and the harness refuses a name
// the plugin imports that is not in that file. Area constants come from the pin's sources, never from here.
import { jsx } from './fake-react.mjs'

/** A UI-kit component: renders as a host node whose type is the component's name, props kept. */
export function component(name) {
  const fn = props => jsx(name, props)
  Object.defineProperty(fn, 'name', { value: name })
  return fn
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
