import { autoUpdate, computePosition, flip, offset, shift } from '@floating-ui/dom'
import { posToDOMRect, type ChainedCommands, type Editor } from '@tiptap/core'
import type { Transaction } from '@tiptap/pm/state'
import {
  Bold,
  Code,
  CodeXml,
  Heading1,
  Heading2,
  Heading3,
  Italic,
  List,
  ListChecks,
  ListOrdered,
  Minus,
  Quote,
  Strikethrough,
  Type,
  type LucideIcon,
} from 'lucide-react'
import { useId, useLayoutEffect, useReducer, useRef, useState, type ReactNode, type RefObject } from 'react'
import { createPortal } from 'react-dom'

import { useT, type MessageKey } from '../i18n/i18n'
import type { WikilinkStorage } from './visualWikilinks'
import type { NoteTitle } from './wikilinks'

type Action = {
  label: MessageKey
  icon: LucideIcon
  run: (chain: ChainedCommands) => ChainedCommands
}

const BLOCKS: Action[] = [
  { label: 'editor.text', icon: Type, run: (c) => c.setParagraph() },
  { label: 'editor.heading1', icon: Heading1, run: (c) => c.setHeading({ level: 1 }) },
  { label: 'editor.heading2', icon: Heading2, run: (c) => c.setHeading({ level: 2 }) },
  { label: 'editor.heading3', icon: Heading3, run: (c) => c.setHeading({ level: 3 }) },
  { label: 'editor.bulletList', icon: List, run: (c) => c.toggleBulletList() },
  { label: 'editor.orderedList', icon: ListOrdered, run: (c) => c.toggleOrderedList() },
  { label: 'editor.tasks', icon: ListChecks, run: (c) => c.toggleTaskList() },
  { label: 'editor.quote', icon: Quote, run: (c) => c.toggleBlockquote() },
  { label: 'editor.codeBlock', icon: CodeXml, run: (c) => c.toggleCodeBlock() },
  { label: 'editor.divider', icon: Minus, run: (c) => c.setHorizontalRule() },
]

const MARKS: (Action & { mark: string })[] = [
  { mark: 'bold', label: 'editor.bold', icon: Bold, run: (c) => c.toggleBold() },
  { mark: 'italic', label: 'editor.italic', icon: Italic, run: (c) => c.toggleItalic() },
  { mark: 'strike', label: 'editor.strike', icon: Strikethrough, run: (c) => c.toggleStrike() },
  { mark: 'code', label: 'editor.inlineCode', icon: Code, run: (c) => c.toggleCode() },
]

type PopupProps = { editor: Editor; above?: boolean; block?: HTMLElement; children: ReactNode }

function Popup({ editor, above, block, children }: PopupProps) {
  const panel = useRef<HTMLDivElement>(null)
  const { from, to } = editor.state.selection

  useLayoutEffect(() => {
    const element = panel.current!
    const anchor = block ?? {
      contextElement: editor.view.dom,
      getBoundingClientRect: () => {
        const { from, to } = editor.state.selection
        return posToDOMRect(editor.view, from, to)
      },
    }
    return autoUpdate(anchor, element, () => {
      if (editor.isDestroyed) return
      computePosition(anchor, element, {
        strategy: 'fixed',
        placement: above ? 'top' : 'bottom-start',
        middleware: [offset(8), flip({ padding: 8 }), shift({ padding: 8 })],
      }).then(({ x, y }) => {
        Object.assign(element.style, { left: x + 'px', top: y + 'px', visibility: 'visible' })
      })
    })
  }, [editor, above, block, from, to])

  return createPortal(
    <div
      ref={panel}
      className="popover invisible fixed z-50 p-1"
      onMouseDown={(event) => event.preventDefault()}
    >
      {children}
    </div>,
    document.body,
  )
}

/** Only the menus re-render as the selection and active marks change. */
export function EditorMenus({ editor }: { editor: Editor }) {
  const t = useT()
  const [, refresh] = useReducer((n: number) => n + 1, 0)
  const [dismissed, setDismissed] = useState(false)

  useLayoutEffect(() => {
    function update({ transaction }: { transaction: Transaction }) {
      // Others' cursors and link colors don't bring back a menu the user closed.
      if (transaction.docChanged || transaction.selectionSet) setDismissed(false)
      refresh()
    }
    editor.on('transaction', update)
    return () => {
      editor.off('transaction', update)
    }
  }, [editor])

  if (dismissed || !editor.isFocused || editor.isActive('codeBlock')) return null
  const { empty, $from } = editor.state.selection
  if (!empty) {
    return (
      <Popup editor={editor} above>
        <div role="group" aria-label={t('editor.format')} className="flex gap-0.5">
          {MARKS.map(({ label, mark, icon: Icon, run }) => (
            <button
              key={mark}
              type="button"
              className="button-icon aria-pressed:bg-accent-100 aria-pressed:text-accent-700 dark:aria-pressed:bg-accent-500/20 dark:aria-pressed:text-accent-300"
              title={t(label)}
              aria-label={t(label)}
              aria-pressed={editor.isActive(mark)}
              onClick={() => run(editor.chain().focus()).run()}
            >
              <Icon className="size-4" />
            </button>
          ))}
        </div>
      </Popup>
    )
  }

  const link = typedLink(editor)
  if (link) {
    const titles = (editor.storage as { wikilink?: WikilinkStorage }).wikilink?.titles?.titles ?? []
    const options = suggestedTitles(titles, link.query)
    return options.length ? (
      <LinkMenu key={link.query} editor={editor} from={link.from} options={options} dismiss={() => setDismissed(true)} />
    ) : null
  }

  const line = $from.parent.textContent
  if ($from.depth !== 1 || $from.parentOffset !== line.length || !/^\/[^/\n]*$/.test(line)) return null
  const query = line.slice(1).toLowerCase()
  const items = BLOCKS.filter(({ label }) => t(label).toLowerCase().includes(query))
  return items.length ? (
    <BlockMenu key={line} editor={editor} items={items} dismiss={() => setDismissed(true)} />
  ) : null
}

type BlockMenuProps = {
  editor: Editor
  items?: Action[]
  insert?: { after: number; block: HTMLElement; trigger: RefObject<HTMLButtonElement | null> }
  dismiss: () => void
}

export function BlockMenu({ editor, items = BLOCKS, insert, dismiss }: BlockMenuProps) {
  const t = useT()
  const id = useId()
  const [index, select] = useState(0)
  const active = useRef<HTMLButtonElement>(null)

  function choose(item: Action) {
    const { $from, to } = editor.state.selection
    // The + menu never writes a temporary slash or an empty block on cancel.
    const chain = editor.chain()
    if (insert) {
      chain.insertContentAt(insert.after, { type: 'paragraph' }).setTextSelection(insert.after + 1)
    } else {
      chain.focus().deleteRange({ from: $from.start(), to })
    }
    item.run(chain).run()
    if (insert) {
      // Keep focus inside the tap gesture. A deferred focus can lose the first keystrokes.
      editor.view.focus()
      dismiss()
    }
  }

  useMenuKeys({
    dom: insert?.trigger.current ?? editor.view.dom,
    id,
    index,
    count: items.length,
    active,
    select,
    choose: (i) => choose(items[i]),
    dismiss,
  })

  return (
    <Popup editor={editor} block={insert?.block}>
      <div
        id={id}
        role="listbox"
        aria-label={t('editor.blocks')}
        className="max-h-[min(21rem,40dvh)] w-56 overflow-y-auto"
      >
        <div className="px-2 py-1.5 text-xs font-semibold text-zinc-500">{t('editor.blocks')}</div>
        {items.map(({ label, icon: Icon }, i) => (
          <button
            key={label}
            ref={i === index ? active : undefined}
            type="button"
            id={id + '-' + i}
            role="option"
            tabIndex={-1}
            aria-selected={i === index}
            onMouseEnter={() => select(i)}
            onClick={() => choose(items[i])}
            className="flex w-full items-center gap-3 rounded-lg px-2 py-1.5 text-sm aria-selected:bg-zinc-100 dark:aria-selected:bg-zinc-800"
          >
            <span className="rounded-md border border-zinc-200 p-1.5 dark:border-zinc-700">
              <Icon className="size-4" aria-hidden="true" />
            </span>
            {t(label)}
          </button>
        ))}
      </div>
    </Popup>
  )
}

type MenuKeys = {
  dom: HTMLElement
  id: string
  index: number
  count: number
  active: RefObject<HTMLButtonElement | null>
  select: (index: number) => void
  choose: (index: number) => void
  dismiss: () => void
}

/** Arrow keys, Enter and Escape drive a listbox while focus and typing stay in the editor. */
function useMenuKeys({ dom, id, index, count, active, select, choose, dismiss }: MenuKeys) {
  useLayoutEffect(() => {
    function keydown(event: KeyboardEvent) {
      if (event.isComposing) return
      switch (event.key) {
        case 'ArrowDown':
          select((index + 1) % count)
          break
        case 'ArrowUp':
          select((index + count - 1) % count)
          break
        case 'Escape':
          dismiss()
          break
        case 'Enter':
          choose(index)
          break
        default:
          return
      }
      event.preventDefault()
      event.stopPropagation()
    }
    // Keep focus and typing in the editor while announcing the active option.
    dom.setAttribute('aria-controls', id)
    dom.setAttribute('aria-activedescendant', id + '-' + index)
    active.current?.scrollIntoView({ block: 'nearest' })
    dom.addEventListener('keydown', keydown, true)
    return () => {
      dom.removeEventListener('keydown', keydown, true)
      dom.removeAttribute('aria-controls')
      dom.removeAttribute('aria-activedescendant')
    }
  })
}

// Titles a link can't hold: they would end it early.
const UNLINKABLE = /[[\]|#\n]/
// Shown at most: typing narrows them down.
const SUGGESTED = 50

/** The `[[` being typed before the caret, outside code. */
function typedLink(editor: Editor) {
  const { $from } = editor.state.selection
  if ($from.parent.type.spec.code || editor.isActive('code')) return null
  const before = $from.parent.textBetween(0, $from.parentOffset, undefined, '\ufffc')
  const match = /(?<!!)\[\[([^\]|#\n\ufffc]*)$/.exec(before)
  return match ? { from: $from.pos - match[0].length, query: match[1] } : null
}

/** The note titles that match what is typed, those starting with it first. */
function suggestedTitles(titles: NoteTitle[], query: string) {
  const typed = query.trim().toLowerCase()
  const seen = new Set<string>()
  const starts: string[] = []
  const contains: string[] = []
  for (const { title } of titles) {
    const key = title.toLowerCase()
    if (seen.has(key) || UNLINKABLE.test(title) || !key.includes(typed)) continue
    seen.add(key)
    ;(key.startsWith(typed) ? starts : contains).push(title)
  }
  return [...starts, ...contains].slice(0, SUGGESTED)
}

type LinkMenuProps = { editor: Editor; from: number; options: string[]; dismiss: () => void }

/** After `[[`, the notes to link to: picking one puts the link in. */
function LinkMenu({ editor, from, options, dismiss }: LinkMenuProps) {
  const t = useT()
  const id = useId()
  const [index, select] = useState(0)
  const active = useRef<HTMLButtonElement>(null)

  function choose(title: string) {
    const { to } = editor.state.selection
    // Over a `]]` already typed after the caret.
    const end = editor.state.doc.textBetween(to, Math.min(to + 2, editor.state.selection.$to.end())) === ']]' ? to + 2 : to
    editor
      .chain()
      .focus()
      .insertContentAt({ from, to: end }, { type: 'wikilink', attrs: { target: title } })
      .run()
  }

  useMenuKeys({
    dom: editor.view.dom,
    id,
    index,
    count: options.length,
    active,
    select,
    choose: (i) => choose(options[i]),
    dismiss,
  })

  return (
    <Popup editor={editor}>
      <div id={id} role="listbox" aria-label={t('editor.linkToNote')} className="max-h-[min(15rem,40dvh)] w-64 overflow-y-auto">
        {options.map((title, i) => (
          <button
            key={title}
            ref={i === index ? active : undefined}
            type="button"
            id={id + '-' + i}
            role="option"
            tabIndex={-1}
            aria-selected={i === index}
            onMouseEnter={() => select(i)}
            onClick={() => choose(title)}
            className="block w-full truncate rounded-lg px-2 py-1.5 text-left text-sm aria-selected:bg-zinc-100 dark:aria-selected:bg-zinc-800"
          >
            {title}
          </button>
        ))}
      </div>
    </Popup>
  )
}
