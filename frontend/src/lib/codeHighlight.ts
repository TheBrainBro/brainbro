import { useSyncExternalStore } from 'react'

import type { CodeSpan } from './codeGrammars'

/*
 * Colors in code blocks (```js, ```python, ...), the way the Markdown editor
 * colors them. The grammars (lib/codeGrammars) load the first time a note
 * uses a language, so the app's first load doesn't carry them: until then
 * the block stays plain, and whoever listens (`useCodeGrammars`,
 * `onCodeGrammars`) draws it again once they're in.
 */

export type { CodeSpan }

/** Longer code stays plain: coloring it would hold up the page. */
export const MAX_CODE = 100_000

type Grammars = typeof import('./codeGrammars')

let grammars: Grammars | null = null
let loading: Promise<Grammars | null> | null = null
// Languages asked for, so each loads (and tells the listeners) once.
const requested = new Set<string>()
const listeners = new Set<() => void>()
let version = 0

function loaded() {
  version++
  for (const listener of listeners) listener()
}

/** The grammars' module; null if it can't load (offline, say). */
export function loadGrammars(): Promise<Grammars | null> {
  loading ??= import('./codeGrammars').then(
    (module) => (grammars = module),
    () => null,
  )
  return loading
}

function request(language: string) {
  const key = language.toLowerCase()
  if (requested.has(key)) return
  requested.add(key)
  void loadGrammars()
    .then((module) => module?.load(language))
    .then((ready) => ready && loaded())
}

/**
 * The colored spans of `code` in `language`; null while its grammar loads,
 * or if there is none for it: the block stays plain.
 */
export function codeSpans(code: string, language: string): CodeSpan[] | null {
  const name = language.trim()
  if (!name || code.length > MAX_CODE) return null
  const found = grammars?.spans(code, name)
  if (found === undefined) request(name)
  return found ?? null
}

const ESCAPES: Record<string, string> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }
const escape = (text: string) => text.replace(/[&<>"]/g, (char) => ESCAPES[char])

/** `code` as HTML with its colors, escaped; null if it stays plain. */
export function codeHtml(code: string, language: string): string | null {
  const spans = codeSpans(code, language)
  if (!spans?.length) return null
  let html = ''
  let at = 0
  for (const { from, to, className } of spans) {
    html += escape(code.slice(at, from))
    html += `<span class="${className}">${escape(code.slice(from, to))}</span>`
    at = to
  }
  return html + escape(code.slice(at))
}

/** Calls `listener` each time a grammar loads; returns how to stop. */
export function onCodeGrammars(listener: () => void) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** A number that changes each time a grammar loads: render again on it. */
export function useCodeGrammars() {
  return useSyncExternalStore(onCodeGrammars, () => version)
}
