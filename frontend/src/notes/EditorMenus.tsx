import { autoUpdate, computePosition, flip, offset, shift } from '@floating-ui/dom'
import { posToDOMRect, type ChainedCommands, type Editor } from '@tiptap/core'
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
    function update() {
      setDismissed(false)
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

  useLayoutEffect(() => {
    const dom = insert?.trigger.current ?? editor.view.dom
    function keydown(event: KeyboardEvent) {
      if (event.isComposing) return
      switch (event.key) {
        case 'ArrowDown':
          select((index + 1) % items.length)
          break
        case 'ArrowUp':
          select((index + items.length - 1) % items.length)
          break
        case 'Escape':
          dismiss()
          break
        case 'Enter':
          choose(items[index])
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
