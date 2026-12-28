import { autoUpdate } from '@floating-ui/dom'
import type { Editor } from '@tiptap/core'
import type { ResolvedPos } from '@tiptap/pm/model'
import { Selection, type Transaction } from '@tiptap/pm/state'
import { ArrowDown, ArrowUp, GripVertical, Plus } from 'lucide-react'
import { useLayoutEffect, useRef, useState, type PointerEvent } from 'react'

import { useT } from '../i18n/i18n'
import { BlockMenu } from './EditorMenus'

function blockAt(pos: ResolvedPos) {
  if (pos.depth) return pos.before(1)
  // A gap after the last divider has no following node. Keep its controls
  // on the divider so the next move and insert still have a valid target.
  if (!pos.nodeAfter && pos.nodeBefore) return pos.pos - pos.nodeBefore.nodeSize
  return pos.pos
}

// Positions are boundaries in the original document. Move the whole node in
// one transaction so the shared note never sees a delete without its insert.
function moveBlock(editor: Editor, from: number, to: number) {
  const { doc, tr } = editor.state
  const node = doc.nodeAt(from)
  if (!node || (to >= from && to <= from + node.nodeSize)) return
  tr.delete(from, from + node.nodeSize)
  const at = tr.mapping.map(to)
  tr.insert(at, node)
  tr.setSelection(Selection.near(tr.doc.resolve(at + 1)))
  editor.view.dispatch(tr.scrollIntoView())
}

type Slot = { pos: number; top: number }
type Drag = { startY: number; slots: Slot[]; target?: Slot; frame?: number }

/** Hover follows top-level blocks. Touch and keyboard follow the caret. */
export function BlockControls({ editor }: { editor: Editor }) {
  const t = useT()
  const bar = useRef<HTMLDivElement>(null)
  const add = useRef<HTMLButtonElement>(null)
  const drag = useRef<Drag | null>(null)
  const [active, setActive] = useState(() => blockAt(editor.state.selection.$from))
  const [visible, setVisible] = useState(false)
  const [menu, setMenu] = useState<'add' | 'move' | null>(null)
  const [line, setLine] = useState<number | null>(null)
  const { doc } = editor.state
  const { view } = editor
  const block = view.nodeDOM(active)
  const title = view.dom.querySelector('.visual-title .visual-note > :is(p, h1):first-child')
  const first = title ? doc.firstChild!.nodeSize : 0
  const after = active + (doc.nodeAt(active)?.nodeSize ?? 0)

  function cancel() {
    if (drag.current?.frame) cancelAnimationFrame(drag.current.frame)
    drag.current = null
    setLine(null)
  }

  useLayoutEffect(() => {
    const wrapper = bar.current!.parentElement!
    function hover(event: globalThis.PointerEvent) {
      if (event.pointerType === 'touch' || event.buttons || drag.current || menu) return
      const el = event.target instanceof Element && event.target.closest('.visual-note > *')
      if (!el || el.parentElement !== view.dom) return
      const pos = editor.state.doc.resolve(view.posAtDOM(el, 0))
      setActive(blockAt(pos))
      setVisible(true)
    }
    function leave() {
      setVisible(false)
      if (!drag.current && !menu && !bar.current?.matches(':focus-within')) {
        setActive(blockAt(editor.state.selection.$from))
      }
    }
    function sync({ transaction }: { transaction: Transaction }) {
      if (!transaction.docChanged && !transaction.selectionSet) return
      // A remote change invalidates the measured slots. Never move another block.
      cancel()
      setMenu(null)
      setActive(blockAt(editor.state.selection.$from))
      setVisible(false)
    }
    wrapper.addEventListener('pointermove', hover)
    wrapper.addEventListener('pointerleave', leave)
    editor.on('transaction', sync)
    return () => {
      wrapper.removeEventListener('pointermove', hover)
      wrapper.removeEventListener('pointerleave', leave)
      editor.off('transaction', sync)
      if (drag.current?.frame) cancelAnimationFrame(drag.current.frame)
    }
  }, [editor, view, menu])

  useLayoutEffect(() => {
    if (!(block instanceof HTMLElement)) return
    const el = bar.current!
    return autoUpdate(block, el, () => {
      const rect = block.getBoundingClientRect()
      const height = parseFloat(getComputedStyle(block).lineHeight) || 28
      const top =
        rect.top - el.parentElement!.getBoundingClientRect().top + (Math.min(rect.height, height) - 28) / 2
      el.style.setProperty('--block-top', top + 'px')
    })
  }, [block])

  function start(event: PointerEvent<HTMLButtonElement>) {
    if (event.button !== 0 || active < first) return
    event.currentTarget.focus({ preventScroll: true })
    event.currentTarget.setPointerCapture(event.pointerId)
    const top = view.dom.getBoundingClientRect().top
    const slots: Slot[] = []
    let bottom = 0
    // Measure once, relative to the note so scrolling doesn't invalidate the positions.
    doc.forEach((_node, pos) => {
      const rect = (view.nodeDOM(pos) as HTMLElement).getBoundingClientRect()
      if (pos >= first) slots.push({ pos, top: pos ? (bottom + rect.top - top) / 2 : 0 })
      bottom = rect.bottom - top
    })
    slots.push({ pos: doc.content.size, top: bottom + 4 })
    drag.current = { startY: event.clientY, slots }
  }

  function track({ clientX, clientY }: PointerEvent<HTMLButtonElement>) {
    const state = drag.current
    if (!state || (!state.target && Math.abs(clientY - state.startY) < 4)) return
    if (state.frame) cancelAnimationFrame(state.frame)
    const main = view.dom.closest('main')
    function update() {
      if (!state || state !== drag.current) return
      const rect = view.dom.getBoundingClientRect()
      const y = clientY - rect.top
      if (clientX < rect.left - 80 || clientX > rect.right + 80 || y < -12 || y > rect.height) {
        state.target = undefined
        setLine(null)
        return
      }
      const slot = state.slots.reduce((a, b) => (Math.abs(a.top - y) < Math.abs(b.top - y) ? a : b))
      state.target = slot
      setLine(slot.pos === active || slot.pos === after ? null : slot.top)
      if (!main) return
      const bounds = main.getBoundingClientRect()
      const speed = clientY < bounds.top + 80 ? -10 : clientY > bounds.bottom - 40 ? 10 : 0
      if (speed) {
        const before = main.scrollTop
        main.scrollTop += speed
        if (before !== main.scrollTop) state.frame = requestAnimationFrame(update)
      }
    }
    update()
  }

  const previous = doc.resolve(active).nodeBefore
  const next = doc.resolve(after).nodeAfter
  function step(up: boolean) {
    if (up && active > first && previous) moveBlock(editor, active, active - previous.nodeSize)
    if (!up && next) moveBlock(editor, active, after + next.nodeSize)
  }

  return (
    <>
      <div
        className="block-controls"
        ref={bar}
        data-visible={visible || menu || line !== null ? '' : undefined}
        onBlur={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget)) setMenu(null)
        }}
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            cancel()
            setMenu(null)
            view.focus()
          }
        }}
      >
        <button
          type="button"
          ref={add}
          title={t('editor.addBlock')}
          aria-label={t('editor.addBlock')}
          aria-haspopup="listbox"
          aria-expanded={menu === 'add'}
          onClick={(event) => {
            event.currentTarget.focus({ preventScroll: true })
            setMenu(menu === 'add' ? null : 'add')
          }}
        >
          <Plus className="size-[18px]" />
        </button>
        <button
          type="button"
          className="touch-none cursor-grab active:cursor-grabbing"
          data-dragging={line !== null ? '' : undefined}
          title={t('editor.moveBlock')}
          aria-label={t('editor.moveBlock')}
          aria-expanded={menu === 'move'}
          disabled={active < first || (active === first && !next)}
          onPointerDown={start}
          onPointerMove={track}
          onPointerUp={(event) => {
            const state = drag.current
            cancel()
            if (!state) return
            if (state.target) {
              moveBlock(editor, active, state.target.pos)
              view.focus()
            } else if (Math.abs(event.clientY - state.startY) < 4) setMenu(menu === 'move' ? null : 'move')
          }}
          onLostPointerCapture={cancel}
          onKeyDown={(event) => {
            if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return
            event.preventDefault()
            step(event.key === 'ArrowUp')
          }}
          onClick={(event) => {
            if (!event.detail) setMenu(menu === 'move' ? null : 'move')
          }}
        >
          <GripVertical className="size-[18px]" />
        </button>
        {menu === 'move' && (
          <div className="popover absolute top-full left-0 z-20 mt-1 flex p-1">
            <button
              type="button"
              className="button-icon"
              aria-label={t('editor.moveUp')}
              disabled={active <= first}
              onClick={() => step(true)}
            >
              <ArrowUp className="size-4" />
            </button>
            <button
              type="button"
              className="button-icon"
              aria-label={t('editor.moveDown')}
              disabled={!next}
              onClick={() => step(false)}
            >
              <ArrowDown className="size-4" />
            </button>
          </div>
        )}
      </div>
      {line !== null && (
        <div
          className="pointer-events-none absolute inset-x-0 h-0.5 rounded bg-accent-500 before:absolute before:-top-0.5 before:-left-0.5 before:size-1.5 before:rounded-full before:bg-accent-500"
          style={{ top: line }}
        />
      )}
      {menu === 'add' && block instanceof HTMLElement && (
        <BlockMenu
          editor={editor}
          insert={{ after, block, trigger: add }}
          dismiss={() => setMenu(null)}
        />
      )}
    </>
  )
}
