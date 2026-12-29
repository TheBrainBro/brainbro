import { useState, useSyncExternalStore } from 'react'

/** `protected`: in Markdown because the visual editor would change the note. */
export type EditorMode = 'visual' | 'markdown' | 'protected'

/** Which editor the note is in, for the page's menu; null while no editor is up. */
export type EditorChoice = {
  mode: EditorMode
  uploading: boolean
  /** Images, attachments, tables or HTML: the visual editor can't show this note at all. */
  sourceOnly: boolean
} | null

/** Lets the page switch the note's editor from its menu. */
export class EditorSwitch {
  private state: EditorChoice = null
  private listeners = new Set<() => void>()
  private switcher: (() => void) | null = null

  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  getSnapshot = () => this.state

  /** Switches between the visual editor and Markdown, when the note allows it. */
  toggle() {
    this.switcher?.()
  }

  attach(state: EditorChoice, switcher: (() => void) | null) {
    this.switcher = switcher
    if (JSON.stringify(state) === JSON.stringify(this.state)) return
    this.state = state
    for (const listener of this.listeners) listener()
  }
}

/** A switch for the page's editor, and what it shows now. */
export function useEditorSwitch() {
  const [control] = useState(() => new EditorSwitch())
  return [control, useSyncExternalStore(control.subscribe, control.getSnapshot)] as const
}
