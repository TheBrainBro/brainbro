import { EditorView } from '@codemirror/view'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import type { Editor } from '@tiptap/core'
import { GapCursor } from '@tiptap/pm/gapcursor'
import { MemoryRouter, useLocation } from 'react-router'
import { IDBFactory } from 'fake-indexeddb'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as Y from 'yjs'

import { AppRoutes } from '../App'
import type { Item } from '../items/api'
import { LiveNote } from '../notes/live'
import { PageEditor } from '../notes/PageEditor'
import { FakeLiveServer } from '../test/liveServer'

const MARKDOWN = '# Title\n\n* star bullet\n__bold__ and *em*\\\nhard break\n\n    indented code\n'

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function makeItem(overrides: Partial<Item>): Item {
  return {
    id: crypto.randomUUID(),
    kind: 'note',
    status: 'inbox',
    title: '',
    body: '',
    url: '',
    metadata: {},
    preview_status: '',
    preview_image_url: null,
    file_url: null,
    collections: [],
    version: 'v1',
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
    created_by: '',
    created_via: 'web',
    edited_by: '',
    edited_via: '',
    edited_logo: '',
    created_logo: '',
    edited_at: null,
    public_slug: null,
    public_url: null,
    published_at: null,
    public_listed: true,
    ...overrides,
  }
}

let items: Item[]
let patches: { id: string; body?: string; title?: string }[]
let captures: unknown[]
let uploads: Array<(result: Response) => void>
let triages: { ids: string[]; action: string }[]
let server: FakeLiveServer
// When set, creating a note waits for it: as a slow network would.
let captureGate: Promise<void> | null

function setUp() {
  items = []
  patches = []
  captures = []
  uploads = []
  triages = []
  captureGate = null
  // Notes open live: the server builds each one's document from its body.
  server = new FakeLiveServer((id) => items.find((item) => item.id === id)?.body ?? '')
  vi.stubGlobal('WebSocket', server.WebSocket)
  // A fresh device: nothing kept from other tests.
  vi.stubGlobal('indexedDB', new IDBFactory())
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    if (url === '/api/auth/session/') {
      return jsonResponse({ authenticated: true, user: { id: 1, username: 'alex' } })
    }
    if (url === '/api/note-images/' && method === 'POST') {
      return new Promise<Response>((resolve) => uploads.push(resolve))
    }
    if (url === '/api/items/triage/') {
      const payload = JSON.parse(String(init?.body))
      triages.push(payload)
      for (const item of items.filter((candidate) => payload.ids.includes(candidate.id))) {
        if (payload.action === 'archive') item.status = 'archived'
      }
      if (payload.action === 'delete') {
        items = items.filter((item) => !payload.ids.includes(item.id))
      }
      return jsonResponse([])
    }
    if (url === '/api/items/capture/') {
      const payload = JSON.parse(String(init?.body))
      captures.push(payload)
      await captureGate
      const item = makeItem({ body: payload.text, version: `v-${payload.text}` })
      items = [item, ...items]
      return jsonResponse(item, 201)
    }
    if (url.startsWith('/api/revisions/?item=')) {
      const at = new Date().toISOString()
      const revision = { item: 'n1', board: null, title: '', by: 'Claude', via: 'mcp' }
      return jsonResponse({
        count: 1,
        next: null,
        results: [
          { ...revision, id: 'r1', restored_from: null, restored_from_at: null, created_at: at, updated_at: at },
        ],
      })
    }
    if (url === '/api/revisions/r1/') {
      return jsonResponse({ id: 'r1', item: 'n1', title: '', body: items[0].body, by: 'Claude', via: 'mcp' })
    }
    if (url === '/api/items/note-titles/') {
      return jsonResponse(items.filter((item) => item.title).map(({ id, title }) => ({ id, title })))
    }
    const detail = url.match(/^\/api\/items\/([^/]+)\/$/)
    if (detail) {
      const item = items.find((candidate) => candidate.id === detail[1])
      if (!item) return jsonResponse({ detail: 'Not found.' }, 404)
      if (method === 'PATCH') {
        const changes = JSON.parse(String(init?.body)) as { body?: string; title?: string }
        patches.push({ id: item.id, ...changes })
        Object.assign(item, changes, {
          version: `v-${changes.body ?? changes.title}`,
        })
      }
      return jsonResponse(item)
    }
    return jsonResponse({ count: items.length, next: null, previous: null, results: items })
  })
  vi.stubGlobal('fetch', fetchMock)
}

function Location() {
  const { pathname, state } = useLocation()
  return <output data-testid="location" data-background={state?.background?.pathname}>{pathname}</output>
}

function renderAt(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <AppRoutes />
        <Location />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

async function editor() {
  // A live note shows once it has synced, which can take a moment under load.
  const content = await screen.findByRole('textbox', { name: 'Note' }, { timeout: 3000 })
  return EditorView.findFromDOM(content)!
}

function type(view: EditorView, text: string) {
  act(() => view.dispatch({ changes: { from: view.state.doc.length, insert: text } }))
}

beforeEach(() => {
  setUp()
  localStorage.clear()
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function pasteImage(dom: HTMLElement, name: string) {
  const file = new File(['image'], name, { type: 'image/png' })
  fireEvent.paste(dom, { clipboardData: { files: [file], getData: () => '' } })
}

/** The note menu's item that switches editors, once the menu is open. */
async function editorSwitch(name: 'Edit as Markdown' | 'Edit visually') {
  fireEvent.click(await screen.findByRole('button', { name: 'More actions' }))
  return screen.findByRole('menuitem', { name })
}

async function visualEditor() {
  const dom = await screen.findByRole('textbox', { name: 'Note' }, { timeout: 3000 })
  expect(dom).toHaveClass('visual-note')
  return (dom as HTMLElement & { editor: Editor }).editor
}

describe('Visual note editor', () => {
  // ProseMirror measures the caret to place the menus. jsdom has no layout.
  beforeEach(() => {
    vi.stubGlobal(
      'URL',
      class extends URL {
        static createObjectURL() {
          return 'blob:local'
        }
        static revokeObjectURL() {}
      },
    )
    Range.prototype.getClientRects ??= () => [] as unknown as DOMRectList
    Range.prototype.getBoundingClientRect ??= () => new DOMRect()
  })

  it('offers blocks on a new note and hands Markdown to the live session', async () => {
    renderAt('/notes/new')
    const rich = await visualEditor()
    act(() => {
      rich.view.focus()
      rich.commands.insertContent('/hea')
    })
    const option = await screen.findByRole('option', { name: 'Heading 2' })
    fireEvent.keyDown(rich.view.dom, { key: 'ArrowDown' })
    expect(rich.view.dom).toHaveAttribute('aria-activedescendant', option.id)
    fireEvent.keyDown(rich.view.dom, { key: 'Enter' })
    expect(rich.view.dom).not.toHaveAttribute('aria-controls')
    act(() => { rich.commands.insertContent('Checklist') })
    expect(rich.view.dom.querySelector('h2')).toHaveTextContent('Checklist')
    fireEvent.keyDown(rich.view.dom, { key: 's', ctrlKey: true })
    await waitFor(() => expect(captures).toEqual([{ text: '## Checklist', kind: 'note' }]))
    await waitFor(() => expect(rich.isDestroyed).toBe(true), { timeout: 3000 })
    expect((await visualEditor()).getMarkdown()).toBe('## Checklist')
  })

  it('opens + without editing, then inserts below the hovered block instead of the caret', async () => {
    const body = 'Trip\n\nDay one\n\nDay two'
    items = [makeItem({ id: 'n1', body })]
    renderAt('/notes/n1')
    const rich = await visualEditor()
    await waitFor(() => expect(rich.view.dom).toHaveFocus())
    const add = screen.getByRole('button', { name: 'Add block below' })
    fireEvent.pointerMove(screen.getByText('Day one'))
    fireEvent.click(add)
    expect(await screen.findByRole('listbox', { name: 'Basic blocks' })).toBeInTheDocument()
    fireEvent.keyDown(add, { key: 'Escape' })
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(rich.getMarkdown()).toBe(body)
    fireEvent.click(add)
    fireEvent.click(screen.getByRole('option', { name: 'Heading 2' }))
    act(() => { rich.commands.insertContent('Plans') })
    await waitFor(() => expect(server.text('n1')).toBe('Trip\n\nDay one\n\n## Plans\n\nDay two'))
  })

  it('moves a formatted block past an entire list and undoes in one step', async () => {
    const body = 'Trip\n\n**Pack** bags\n\n- [x] Map\n- [ ] Keys'
    items = [makeItem({ id: 'n1', body })]
    renderAt('/notes/n1')
    const rich = await visualEditor()
    await waitFor(() => expect(rich.view.dom).toHaveFocus())
    const handle = screen.getByRole('button', { name: /Drag to move/ })
    fireEvent.pointerMove(screen.getByText('Trip'))
    expect(handle).toBeDisabled()
    fireEvent.pointerMove(rich.view.dom.querySelector('strong')!)
    fireEvent.keyDown(handle, { key: 'ArrowUp' })
    expect(rich.getMarkdown()).toBe(body)
    fireEvent.keyDown(handle, { key: 'ArrowDown' })
    await waitFor(() => expect(server.text('n1')).toBe('Trip\n\n- [x] Map\n- [ ] Keys\n\n**Pack** bags'))
    fireEvent.keyDown(rich.view.dom, { key: 'z', ctrlKey: true })
    await waitFor(() => expect(server.text('n1')).toBe(body))
  })

  it('moves the last divider back up from a trailing gap cursor', async () => {
    items = [makeItem({ id: 'n1', body: 'Trip\n\nDetails' })]
    renderAt('/notes/n1')
    const rich = await visualEditor()
    await waitFor(() => expect(rich.view.dom).toHaveFocus())
    act(() => {
      rich.commands.insertContentAt(rich.state.doc.content.size, { type: 'horizontalRule' })
      const { doc, tr } = rich.state
      rich.view.dispatch(tr.setSelection(new GapCursor(doc.resolve(doc.content.size))))
    })
    const handle = screen.getByRole('button', { name: /Drag to move/ })
    fireEvent.keyDown(handle, { key: 'ArrowUp' })
    expect(rich.state.doc.child(1).type.name).toBe('horizontalRule')
    expect(rich.state.doc.lastChild?.textContent).toBe('Details')
  })

  it('dismisses the block picker when another session changes its insertion point', async () => {
    items = [makeItem({ id: 'n1', body: 'Trip\n\nLunch' })]
    renderAt('/notes/n1')
    const rich = await visualEditor()
    await waitFor(() => expect(rich.view.dom).toHaveFocus())
    fireEvent.click(screen.getByRole('button', { name: 'Add block below' }))
    expect(await screen.findByRole('listbox')).toBeInTheDocument()
    server.edit('n1', (text) => text.insert(6, 'Walk\n\n'))
    await waitFor(() => expect(rich.getMarkdown()).toBe('Trip\n\nWalk\n\nLunch'))
    expect(screen.queryByRole('listbox')).toBeNull()
  })

  it('formats a selection, accepts a remote edit and undoes only the local change', async () => {
    items = [makeItem({ id: 'n1', body: 'Trip plan' })]
    renderAt('/notes/n1')
    const rich = await visualEditor()
    act(() => {
      rich.view.focus()
      rich.commands.setTextSelection({ from: 1, to: 5 })
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Bold' }))
    await waitFor(() => expect(server.text('n1')).toBe('**Trip** plan'))
    // Edit inside the formatted range as well as outside it. Undo must
    // remove only the markers, never resurrect the original first letter.
    server.edit('n1', (text) => {
      text.delete(2, 1)
      text.insert(2, 'G')
      text.insert(text.length, '!')
    })
    await waitFor(() => expect(rich.getMarkdown()).toBe('**Grip** plan!'))
    fireEvent.keyDown(rich.view.dom, { key: 'z', ctrlKey: true })
    await waitFor(() => expect(server.text('n1')).toBe('Grip plan!'))
    expect(rich.getMarkdown()).toBe('Grip plan!')
    expect(patches).toEqual([])
  })

  it('writes and reads once for a burst of edits in the same frame', async () => {
    items = [makeItem({ id: 'n1', body: 'Plan' })]
    const live = new LiveNote('n1')
    await waitFor(() => expect(live.getSnapshot().ready).toBe(true))
    const view = render(<PageEditor live={live} />)
    try {
      const rich = await visualEditor()
      const write = vi.spyOn(live, 'setText')
      const parse = vi.spyOn(rich.markdown!, 'parse')
      act(() => {
        for (const c of 'ning') rich.view.dispatch(rich.state.tr.insertText(c))
      })
      expect(write).not.toHaveBeenCalled()
      await waitFor(() => expect(server.text('n1')).toBe('Planning'))
      expect(write).toHaveBeenCalledTimes(1)
      act(() => {
        for (const c of '...') live.doc.transact(() => live.text.insert(live.text.length, c), 'peer')
      })
      expect(parse).not.toHaveBeenCalled()
      await waitFor(() => expect(rich.getMarkdown()).toBe('Planning...'))
      expect(parse).toHaveBeenCalledTimes(1)
      expect(write).toHaveBeenCalledTimes(1)
    } finally {
      view.unmount()
      live.destroy()
    }
  })

  it.each(['local', 'remote'])('keeps both edits and undoes only ours when %s edits arrive first', async (first) => {
    items = [makeItem({ id: 'n1', body: 'Trip plan' })]
    const live = new LiveNote('n1')
    await waitFor(() => expect(live.getSnapshot().ready).toBe(true))
    const view = render(<PageEditor live={live} />)
    try {
      const rich = await visualEditor()
      const local = () => rich.view.dispatch(rich.state.tr.insertText('map', 6, 10))
      const remote = () => {
        live.doc.transact(() => live.text.insert(0, 'My '), 'peer')
        live.doc.transact(() => live.text.insert(live.text.length, '!'), 'peer')
      }
      act(() => {
        for (const edit of first === 'local' ? [local, remote] : [remote, local]) edit()
      })
      await waitFor(() => expect(rich.getMarkdown()).toBe('My Trip map!'))
      expect(server.text('n1')).toBe('My Trip map!')
      fireEvent.keyDown(rich.view.dom, { key: 'z', ctrlKey: true })
      expect(rich.getMarkdown()).toBe('My Trip plan!')
      expect(server.text('n1')).toBe('My Trip plan!')
      fireEvent.keyDown(rich.view.dom, { key: 'z', ctrlKey: true, shiftKey: true })
      expect(server.text('n1')).toBe('My Trip map!')
    } finally {
      view.unmount()
      live.destroy()
    }
  })

  it('hands a paste to Markdown past a remote change it cannot show in the same frame', async () => {
    items = [makeItem({ id: 'n1', body: 'Trip plan' })]
    const live = new LiveNote('n1')
    await waitFor(() => expect(live.getSnapshot().ready).toBe(true))
    const view = render(<PageEditor live={live} autoFocus />)
    try {
      const rich = await visualEditor()
      act(() => {
        rich.commands.setTextSelection({ from: 6, to: 10 })
        live.doc.transact(() => live.text.insert(0, '![Map](attachments/map.png)\n\n'), 'peer')
        fireEvent.paste(rich.view.dom, {
          clipboardData: { getData: (type: string) => (type === 'text/plain' ? '<kbd>map</kbd>' : '') },
        })
      })
      await waitFor(() => expect(server.text('n1')).toBe('![Map](attachments/map.png)\n\nTrip <kbd>map</kbd>'))
      // Changes after the fallback reach the Markdown editor without breaking the old one.
      act(() => { live.doc.transact(() => live.text.insert(live.text.length, ' and more'), 'peer') })
      expect(server.text('n1')).toBe('![Map](attachments/map.png)\n\nTrip <kbd>map</kbd> and more')
    } finally {
      view.unmount()
      live.destroy()
    }
  })

  it('keeps writing every frame after a write fails', async () => {
    items = [makeItem({ id: 'n1', body: 'Plan' })]
    const live = new LiveNote('n1')
    await waitFor(() => expect(live.getSnapshot().ready).toBe(true))
    const view = render(<PageEditor live={live} />)
    const swallow = (event: ErrorEvent) => event.preventDefault()
    window.addEventListener('error', swallow)
    try {
      const rich = await visualEditor()
      const write = vi.spyOn(live, 'setText').mockImplementationOnce(() => { throw new Error('write failed') })
      act(() => { rich.commands.insertContentAt(5, 's') })
      await waitFor(() => expect(write).toHaveBeenCalledTimes(1))
      act(() => { rich.commands.insertContentAt(6, '!') })
      await waitFor(() => expect(server.text('n1')).toBe('Plans!'))
    } finally {
      window.removeEventListener('error', swallow)
      view.unmount()
      live.destroy()
    }
  })

  it('flushes before undo, hiding the page or unmounting between frames', async () => {
    items = [makeItem({ id: 'n1', body: 'Trip' })]
    const view = renderAt('/notes/n1')
    const rich = await visualEditor()
    act(() => { rich.commands.insertContent('!') })
    fireEvent.keyDown(rich.view.dom, { key: 'z', ctrlKey: true })
    expect(rich.getMarkdown()).toBe('Trip')
    act(() => { rich.commands.insertContentAt(5, ' plan') })
    fireEvent(window, new Event('pagehide'))
    expect(server.text('n1')).toBe('Trip plan')
    act(() => { rich.commands.insertContentAt(10, '!') })
    view.unmount()
    expect(server.text('n1')).toBe('Trip plan!')
  })

  it('hands the last frame of a new draft to the live session', async () => {
    let release!: () => void
    captureGate = new Promise((resolve) => (release = resolve))
    renderAt('/notes/new')
    const rich = await visualEditor()
    act(() => { rich.commands.insertContent('Plan') })
    fireEvent.keyDown(rich.view.dom, { key: 's', ctrlKey: true })
    await waitFor(() => expect(captures).toHaveLength(1))
    // Keep the next animation frame pending until the draft has unmounted.
    vi.stubGlobal('requestAnimationFrame', () => 1)
    act(() => { rich.commands.insertContent('!') })
    release()
    await waitFor(() => expect(rich.isDestroyed).toBe(true), { timeout: 3000 })
    expect(server.text(items[0].id)).toBe('Plan!')
  })

  it('switches modes without rewriting the document or losing draft text', async () => {
    renderAt('/notes/new')
    const rich = await visualEditor()
    act(() => { rich.commands.insertContent('Draft') })
    // The switch is in the note's menu, which a new note gets once it is created and live.
    await waitFor(() => expect(items).toHaveLength(1))
    await waitFor(() => expect(server.text(items[0].id)).toBe('Draft'))
    fireEvent.click(await editorSwitch('Edit as Markdown'))
    const source = await editor()
    expect(source.state.doc.toString()).toBe('Draft')
    type(source, ' **plan**')
    fireEvent.click(await editorSwitch('Edit visually'))
    expect((await visualEditor()).view.dom.querySelector('strong')).toHaveTextContent('plan')
  })

  it('protects noncanonical source on open without changing the next note’s preference', async () => {
    items = [makeItem({ id: 'n1', body: MARKDOWN })]
    renderAt('/notes/n1')
    expect((await editor()).state.doc.toString()).toBe(MARKDOWN)
    expect(server.text('n1')).toBe(MARKDOWN)
    expect(localStorage.getItem('brainbro:note-editor')).toBeNull()
  })

  it('lets the user edit noncanonical source visually after confirming the rewrite', async () => {
    items = [makeItem({ id: 'n1', body: MARKDOWN })]
    renderAt('/notes/n1')
    await editor()
    fireEvent.click(await editorSwitch('Edit visually'))
    const dialog = await screen.findByRole('alertdialog', { name: 'Edit this note visually?' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Edit visually' }))
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Note' })).toHaveClass('visual-note'))
    const rich = await visualEditor()
    // Opening rewrites nothing; the first edit does.
    expect(server.text('n1')).toBe(MARKDOWN)
    act(() => { rich.commands.insertContentAt(rich.state.doc.content.size, { type: 'paragraph', content: [{ type: 'text', text: 'More' }] }) })
    // The visual form of the note, with its final blank line kept.
    await waitFor(() => expect(server.text('n1')).toBe(rich.getMarkdown() + '\n'))
    expect(server.text('n1')).toContain('More')
  })

  it('opens a note that ends in blank lines visually and keeps them', async () => {
    items = [makeItem({ id: 'n1', body: 'Plan\n\n\n\n' })]
    renderAt('/notes/n1')
    const rich = await visualEditor()
    act(() => { rich.commands.insertContentAt(5, ' ahead') })
    await waitFor(() => expect(server.text('n1')).toBe('Plan ahead\n\n\n\n'))
  })

  it('keeps a note with images in Markdown and says why', async () => {
    items = [makeItem({ id: 'n1', body: 'Plan\n\n![Map](attachments/map.png)' })]
    renderAt('/notes/n1')
    await editor()
    expect(await editorSwitch('Edit visually')).toBeDisabled()
    expect(screen.getByText('This note has images, attachments, tables or HTML that only the Markdown editor shows.')).toBeInTheDocument()
  })

  it('writes task checkboxes back to Markdown', async () => {
    items = [makeItem({ id: 'n1', body: '- [ ] Bring a map' })]
    renderAt('/notes/n1')
    const rich = await visualEditor()
    fireEvent.click(within(rich.view.dom).getByRole('checkbox', { name: 'Bring a map' }))
    await waitFor(() => expect(server.text('n1')).toBe('- [x] Bring a map'))
  })

  it('keeps the source view mounted until all pasted files are linked, even after typing', async () => {
    items = [makeItem({ id: 'n1', body: 'Plan' })]
    renderAt('/notes/n1')
    const rich = await visualEditor()
    await waitFor(() => expect(rich.view.dom).toHaveFocus())
    pasteImage(rich.view.dom, 'map.png')
    const view = await editor()
    await waitFor(() => expect(uploads).toHaveLength(1))
    act(() => view.dispatch({ changes: { from: 0, insert: 'My ' }, selection: { anchor: 0 } }))
    const toggle = await editorSwitch('Edit visually')
    expect(toggle).toBeDisabled()
    fireEvent.click(toggle)
    expect(view.dom.isConnected).toBe(true)
    fireEvent.keyDown(toggle, { key: 'Escape' })

    pasteImage(view.contentDOM, 'logo.png')
    await waitFor(() => expect(uploads).toHaveLength(2))
    uploads[1](jsonResponse({ src: 'attachments/logo.png' }))
    await waitFor(() => expect(server.text('n1')).toBe('![logo](attachments/logo.png)My Plan'))
    expect(await editorSwitch('Edit visually')).toBeDisabled()
    uploads[0](jsonResponse({ src: 'attachments/map.png' }))
    await waitFor(() => expect(screen.getByRole('menuitem', { name: 'Edit visually' })).toBeEnabled())
    expect(server.text('n1')).toBe('![logo](attachments/logo.png)My Plan![map](attachments/map.png)')
  })

  it('finishes the upload in a new draft before handing its text to the live editor', async () => {
    localStorage.setItem('brainbro:note-editor', 'markdown')
    renderAt('/notes/new')
    const view = await editor()
    type(view, 'Plan')
    act(() => view.dispatch({ selection: { anchor: 4 } }))
    pasteImage(view.contentDOM, 'map.png')
    await waitFor(() => expect(uploads).toHaveLength(1))
    fireEvent.keyDown(view.contentDOM, { key: 's', ctrlKey: true })
    await waitFor(() => expect(items).toHaveLength(1), { timeout: 3000 })
    const id = items[0].id
    await waitFor(() => expect(server.room(id).sockets.size).toBe(1))
    expect(server.text(id)).toBe('Plan')
    expect(view.dom.isConnected).toBe(true)
    uploads[0](jsonResponse({ src: 'attachments/map.png' }))
    await waitFor(() => expect(server.text(id)).toBe('Plan![map](attachments/map.png)'))
    expect(view.dom.isConnected).toBe(false)
  })

  it('falls back on a remote attachment without dropping the original text', async () => {
    items = [makeItem({ id: 'n1', body: 'Plan' })]
    renderAt('/notes/n1')
    await visualEditor()
    const attachment = '\n\n![Map](attachments/map.png)'
    server.edit('n1', (text) => text.insert(4, attachment))
    await waitFor(() => expect(screen.queryByRole('textbox', { name: 'Note' })).not.toHaveClass('visual-note'))
    expect((await editor()).state.doc.toString()).toBe('Plan' + attachment)
    expect(server.text('n1')).toBe('Plan' + attachment)
    // Why it can't go back stays up to date, although the visual editor never called onChange.
    expect(await editorSwitch('Edit visually')).toBeDisabled()
  })

  it('waits for a half-typed remote change to read back, keeping both edits', async () => {
    items = [makeItem({ id: 'n1', body: 'Plan' })]
    renderAt('/notes/n1')
    const rich = await visualEditor()
    server.edit('n1', (text) => text.insert(4, ' **bo'))
    await act(() => new Promise((resolve) => setTimeout(resolve, 100)))
    expect(rich.view.dom).toHaveClass('visual-note')
    expect(rich.isEditable).toBe(true)
    // A local edit meanwhile lands next to theirs, without overwriting it.
    act(() => { rich.commands.insertContentAt(1, 'My ') })
    await waitFor(() => expect(server.text('n1')).toBe('My Plan **bo'))
    server.edit('n1', (text) => text.insert(text.length, 'ld**'))
    await waitFor(() => expect(rich.view.dom.querySelector('strong')).toHaveTextContent('bold'))
    expect(server.text('n1')).toBe('My Plan **bold**')
    expect(rich.getMarkdown()).toBe('My Plan **bold**')
  })

  it('never rewrites a half-typed remote change in a note edited visually anyway', async () => {
    items = [makeItem({ id: 'n1', body: MARKDOWN })]
    renderAt('/notes/n1')
    await editor()
    fireEvent.click(await editorSwitch('Edit visually'))
    const dialog = await screen.findByRole('alertdialog', { name: 'Edit this note visually?' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Edit visually' }))
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Note' })).toHaveClass('visual-note'))
    const rich = await visualEditor()
    server.edit('n1', (text) => text.insert('# Title'.length, ' **bo'))
    await act(() => new Promise((resolve) => setTimeout(resolve, 100)))
    expect(rich.getMarkdown()).toMatch(/^# Title\n/)
    act(() => { rich.commands.insertContentAt(rich.state.doc.content.size, { type: 'paragraph', content: [{ type: 'text', text: 'More' }] }) })
    await waitFor(() => expect(server.text('n1')).toContain('More'))
    expect(server.text('n1')).toContain('# Title **bo\n')
    server.edit('n1', (text) => text.insert(text.toString().indexOf('**bo') + 4, 'ld**'))
    await waitFor(() => expect(rich.view.dom.querySelector('h1 strong')).toHaveTextContent('bold'))
    expect(server.text('n1')).toBe(rich.getMarkdown() + '\n')
  })

  it('moves to Markdown at the same place when a remote change never reads back', async () => {
    items = [makeItem({ id: 'n1', body: 'Plan more' })]
    renderAt('/notes/n1')
    const rich = await visualEditor()
    // The caret after "Pl".
    act(() => { rich.commands.setTextSelection(3) })
    server.edit('n1', (text) => text.insert(0, '* '))
    await waitFor(
      () => expect(screen.queryByRole('textbox', { name: 'Note' })).not.toHaveClass('visual-note'),
      { timeout: 5000 },
    )
    const view = await editor()
    expect(view.state.doc.toString()).toBe('* Plan more')
    expect(view.state.selection.main.head).toBe(4)
    expect(server.text('n1')).toBe('* Plan more')
  }, 10000)

  it('keeps a note with a table in Markdown without offering the visual editor', async () => {
    const body = 'intro\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\noutro'
    items = [makeItem({ id: 'n1', body })]
    renderAt('/notes/n1')
    expect((await editor()).state.doc.toString()).toBe(body)
    expect(await editorSwitch('Edit visually')).toBeDisabled()
  })

  it('hands a note edited visually anyway to Markdown when a table arrives', async () => {
    items = [makeItem({ id: 'n1', body: MARKDOWN })]
    renderAt('/notes/n1')
    await editor()
    fireEvent.click(await editorSwitch('Edit visually'))
    const dialog = await screen.findByRole('alertdialog', { name: 'Edit this note visually?' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Edit visually' }))
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Note' })).toHaveClass('visual-note'))
    const table = '| a | b |\n|---|---|\n| 1 | 2 |\n\n'
    server.edit('n1', (text) => text.insert(0, table))
    await waitFor(() => expect(screen.queryByRole('textbox', { name: 'Note' })).not.toHaveClass('visual-note'))
    expect((await editor()).state.doc.toString()).toBe(table + MARKDOWN)
    expect(server.text('n1')).toBe(table + MARKDOWN)
  })

  it('turns a wikilink pasted over a selection into a link', async () => {
    items = [makeItem({ id: 'n1', body: 'See this' })]
    renderAt('/notes/n1')
    const rich = await visualEditor()
    act(() => { rich.commands.setTextSelection({ from: 5, to: 9 }) })
    fireEvent.paste(rich.view.dom, {
      clipboardData: { getData: (type: string) => (type === 'text/plain' ? '[[Trip]]' : '') },
    })
    await waitFor(() => expect(server.text('n1')).toBe('See [[Trip]]'))
    expect(rich.view.dom.querySelector('[data-wikilink]')).toHaveTextContent('Trip')
  })

  it('keeps notes with wikilinks visual, suggests titles after [[ and follows a link', async () => {
    items = [
      makeItem({ id: 'n1', body: 'See [[Trip|the trip]] and [[Nowhere]]' }),
      makeItem({ id: 'n2', title: 'Trip planning', body: 'Flights' }),
    ]
    renderAt('/notes/n1')
    const rich = await visualEditor()
    const links = rich.view.dom.querySelectorAll('[data-wikilink]')
    expect([...links].map((link) => link.textContent)).toEqual(['the trip', 'Nowhere'])
    await waitFor(() => expect(links[1]).toHaveClass('wikilink-unresolved'))

    act(() => {
      rich.commands.focus('end')
      rich.commands.insertContent(' [[trip')
    })
    fireEvent.click(await screen.findByRole('option', { name: 'Trip planning' }))
    await waitFor(() => expect(server.text('n1')).toBe('See [[Trip|the trip]] and [[Nowhere]] [[Trip planning]]'))
    expect(rich.view.dom.isConnected).toBe(true)

    fireEvent.click(rich.view.dom.querySelectorAll('[data-wikilink]')[2], { metaKey: true })
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/notes/n2'))
  })

  it('links a typed [[Title]] without leaving the visual editor', async () => {
    items = [makeItem({ id: 'n1', body: 'Plan' })]
    renderAt('/notes/n1')
    const rich = await visualEditor()
    act(() => { rich.commands.focus('end') })
    for (const character of ' [[Trip]]') {
      act(() => {
        const { from, to } = rich.state.selection
        const handled = rich.view.someProp('handleTextInput', (handle) =>
          handle(rich.view, from, to, character, () => rich.state.tr.insertText(character, from, to)),
        )
        if (!handled) rich.view.dispatch(rich.state.tr.insertText(character, from, to))
      })
    }
    await waitFor(() => expect(server.text('n1')).toBe('Plan [[Trip]]'))
    expect(rich.view.dom.querySelector('[data-wikilink]')).toHaveTextContent('Trip')
  })

  it('shows where the others are, and tells them where this session is', async () => {
    items = [makeItem({ id: 'n1', body: 'Hello there\n\n- **bold** item' })]
    renderAt('/notes/n1')
    const rich = await visualEditor()
    const theirs = new LiveNote('n1', { url: 'ws://localhost/api/live/notes', WebSocket: server.WebSocket })
    try {
      await waitFor(() => expect(theirs.text.toString()).toBe('Hello there\n\n- **bold** item'))
      // As the source editor sends it: a relative position in the Markdown.
      const at = Y.createRelativePositionFromTypeIndex(theirs.text, 'Hello there\n\n- **bo'.length)
      act(() => {
        theirs.awareness.setLocalStateField('user', { name: 'Sam', color: '#ff0000' })
        theirs.awareness.setLocalStateField('cursor', { anchor: at, head: at })
      })
      const caret = await waitFor(() => {
        const found = rich.view.dom.querySelector('.visual-remote-caret')
        expect(found).toHaveTextContent('Sam')
        return found!
      })
      // Between "bo" and "ld", inside the bold text.
      expect(caret.previousSibling?.textContent).toBe('bo')

      act(() => {
        rich.commands.focus()
        rich.commands.setTextSelection(7)
      })
      await waitFor(() => {
        const mine = [...theirs.awareness.getStates().entries()].find(([id]) => id !== theirs.doc.clientID)?.[1]
        const head = mine?.cursor && Y.createAbsolutePositionFromRelativePosition(
          Y.createRelativePositionFromJSON(mine.cursor.head),
          theirs.doc,
        )
        expect(head?.index).toBe('Hello '.length)
      })
    } finally {
      theirs.destroy()
    }
  })
})

describe('NotePage', () => {
  // These tests drive the source editor directly through CodeMirror's API.
  beforeEach(() => {
    localStorage.setItem('brainbro:note-editor', 'markdown')
  })

  it('opens a note from the inbox with its Markdown exactly as stored', async () => {
    items = [makeItem({ id: 'n1', body: MARKDOWN })]
    renderAt('/')
    fireEvent.click(await screen.findByRole('heading', { name: 'Title' }))

    expect(screen.getByTestId('location')).toHaveTextContent('/notes/n1')
    const view = await editor()
    expect(view.state.doc.toString()).toBe(MARKDOWN)
  })

  it("spellchecks with the browser's own language, not the UI's", async () => {
    items = [makeItem({ id: 'n1', body: MARKDOWN })]
    renderAt('/notes/n1')
    const view = await editor()

    expect(view.contentDOM).toHaveAttribute('spellcheck', 'true')
    expect(view.contentDOM).toHaveAttribute('lang', '')
  })

  it('shows the first line of an untitled note as its title, in the text', async () => {
    items = [makeItem({ id: 'n1', title: '', body: 'test\nmore' })]
    renderAt('/notes/n1')
    const view = await editor()

    expect(screen.queryByRole('textbox', { name: 'Note title' })).not.toBeInTheDocument()
    expect(view.contentDOM.querySelector('.cm-note-title')).toHaveTextContent('test')
    expect(view.state.doc.toString()).toBe('test\nmore')
  })

  it('keeps the first line as plain text when the note has a saved title', async () => {
    items = [makeItem({ id: 'n1', title: 'Saved', body: 'test\nmore' })]
    renderAt('/notes/n1')
    const view = await editor()

    expect(await screen.findByRole('textbox', { name: 'Note title' })).toHaveValue('Saved')
    expect(view.contentDOM.querySelector('.cm-note-title')).toBeNull()
  })

  it('lets people update a note title separately from its body', async () => {
    items = [makeItem({ id: 'n1', title: 'Start here: your second brain', body: 'The note body.' })]
    renderAt('/notes/n1')
    await editor()

    const title = await screen.findByRole('textbox', { name: 'Note title' })
    expect(title).toHaveValue('Start here: your second brain')
    fireEvent.change(title, { target: { value: 'A clearer title' } })
    fireEvent.blur(title)

    await waitFor(() => expect(patches).toEqual([{ id: 'n1', title: 'A clearer title' }]))
    expect(title).toHaveValue('A clearer title')
    expect(server.text('n1')).toBe('The note body.')
  })

  it('edits live: typing reaches the server, and edits made elsewhere show up in place', async () => {
    items = [makeItem({ id: 'n1', body: 'start' })]
    renderAt('/notes/n1')
    const view = await editor()
    expect(await screen.findByText('Saved')).toBeInTheDocument()

    type(view, ', mine')
    await waitFor(() => expect(server.text('n1')).toBe('start, mine'))
    server.edit('n1', (text) => text.insert(0, 'Theirs: '))
    await waitFor(() => expect(view.state.doc.toString()).toBe('Theirs: start, mine'))
    // No saves of the whole text, and so no conflicts.
    expect(patches).toEqual([])
  })

  it('shows who else is in the note, and an assistant that edits it', async () => {
    items = [makeItem({ id: 'n1', body: 'start' })]
    renderAt('/notes/n1')
    const view = await editor()

    server.edit('n1', (text) => text.insert(5, ', from Claude'), { name: 'Claude', color: '#7c3aed' })
    await waitFor(() => expect(view.state.doc.toString()).toBe('start, from Claude'))
    expect(await screen.findByLabelText('Also here: Claude')).toBeInTheDocument()
  })

  it('keeps editing offline and merges when back', async () => {
    items = [makeItem({ id: 'n1', body: 'start' })]
    renderAt('/notes/n1')
    const view = await editor()
    await screen.findByText('Saved')

    act(() => server.drop())
    expect(await screen.findByText('Offline, kept on this device', {}, { timeout: 3000 })).toBeInTheDocument()
    type(view, ' offline')
    server.edit('n1', (text) => text.insert(0, 'Meanwhile, '))
    server.up()

    await waitFor(() => expect(server.text('n1')).toBe('Meanwhile, start offline'), { timeout: 5000 })
    await waitFor(() => expect(view.state.doc.toString()).toBe('Meanwhile, start offline'))
  })

  it('creates a new note through the capture pipeline, then edits it live', async () => {
    let release!: () => void
    captureGate = new Promise((resolve) => (release = resolve))
    renderAt('/notes/new')
    const view = await editor()
    type(view, 'https://example.com is a note here')

    await waitFor(() => expect(captures).toHaveLength(1), { timeout: 3000 })
    expect(captures[0]).toEqual({ text: 'https://example.com is a note here', kind: 'note' })
    // Typed while it is being created: it goes live too.
    type(view, '!')
    release()
    await waitFor(() => expect(items).toHaveLength(1))
    const id = items[0].id
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(`/notes/${id}`))

    await waitFor(() => expect(server.text(id)).toBe('https://example.com is a note here!'))
    type(await editor(), '?')
    await waitFor(() => expect(server.text(id)).toBe('https://example.com is a note here!?'))
    expect(captures).toHaveLength(1)
    expect(patches).toEqual([])
  })

  it('keeps unsaved settings open when a new note finishes saving behind them', async () => {
    let release!: () => void
    captureGate = new Promise((resolve) => (release = resolve))
    renderAt('/notes/new')
    type(await editor(), 'Saved behind settings')
    await waitFor(() => expect(captures).toHaveLength(1), { timeout: 3000 })

    fireEvent.click(screen.getByRole('button', { name: 'Account' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Settings' }))
    const dialog = await screen.findByRole('dialog', { name: 'Settings' })
    const name = within(dialog).getByLabelText('Display name')
    fireEvent.change(name, { target: { value: 'Still editing' } })

    release()
    await waitFor(() => expect(items).toHaveLength(1))
    const id = items[0].id
    await waitFor(() => expect(server.text(id)).toBe('Saved behind settings'))
    const location = screen.getByTestId('location')
    await waitFor(() => expect(location).toHaveAttribute('data-background', `/notes/${id}`))
    expect(location).toHaveTextContent('/settings/profile')
    expect(name).toBeInTheDocument()
    expect(name).toHaveValue('Still editing')

    fireEvent.click(within(dialog).getByRole('link', { name: 'Appearance' }))
    await waitFor(() => expect(location).toHaveTextContent('/settings/appearance'))
    fireEvent.keyDown(dialog, { key: 'Escape' })
    await waitFor(() => expect(location).toHaveTextContent(`/notes/${id}`))
    expect((await editor()).state.doc.toString()).toBe('Saved behind settings')
    expect(captures).toHaveLength(1)
  })

  it('restores the draft of a new note after a reload', async () => {
    localStorage.setItem('brainbro:note-draft:new', JSON.stringify({ body: 'from before' }))
    renderAt('/notes/new')
    expect((await editor()).state.doc.toString()).toBe('from before')
    await waitFor(() => expect(captures).toEqual([{ text: 'from before', kind: 'note' }]), {
      timeout: 3000,
    })
  })

  it('archives the note from its header and goes back', async () => {
    items = [makeItem({ id: 'n1', body: 'keep this' })]
    renderAt('/notes/n1')
    await editor()
    fireEvent.click(await screen.findByRole('button', { name: 'More actions' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Archive' }))
    await waitFor(() => expect(triages).toEqual([{ ids: ['n1'], action: 'archive' }]))
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(/^\/$/))
  })

  it('opens the history from its header', async () => {
    items = [makeItem({ id: 'n1', body: 'start' })]
    renderAt('/notes/n1')
    await editor()

    fireEvent.click(screen.getByRole('button', { name: 'More actions' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'History' }))

    const dialog = await screen.findByRole('dialog', { name: 'Note history' })
    const list = await within(dialog).findByRole('list', { name: 'Revisions' })
    expect(list).toHaveTextContent('Claude')
    expect(list).toHaveTextContent('Current version')
    fireEvent.keyDown(dialog, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('deletes the note', async () => {
    items = [makeItem({ id: 'n1', body: 'start' })]
    renderAt('/notes/n1')
    await editor()
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Delete' }))
    const dialog = await screen.findByRole('alertdialog', { name: 'Delete this note?' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))

    await waitFor(() => expect(triages).toEqual([{ ids: ['n1'], action: 'delete' }]))
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(/^\/$/))
    expect(patches).toEqual([])
  })

  it('prints the note as a document, named after its first line, with the latest text', async () => {
    items = [makeItem({ id: 'n1', body: '# Trip plan\n\nPack **light**' })]
    const print = vi.fn()
    vi.stubGlobal('print', print)
    renderAt('/notes/n1')
    const view = await editor()
    type(view, ' and early')
    const title = document.title

    fireEvent.click(screen.getByRole('button', { name: 'More actions' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Export PDF' }))
    await waitFor(() => expect(print).toHaveBeenCalledOnce())
    const page = document.querySelector('.print-root')!
    expect(page.querySelector('h1')).toHaveTextContent('Trip plan')
    expect(page).toHaveTextContent('Pack light and early')
    expect(document.title).toBe('Trip plan')

    act(() => window.dispatchEvent(new Event('afterprint')))
    expect(document.querySelector('.print-root')).toBeNull()
    expect(document.title).toBe(title)
  })

  it('prints the note on Cmd+P instead of the page', async () => {
    items = [makeItem({ id: 'n1', body: 'short note' })]
    const print = vi.fn()
    vi.stubGlobal('print', print)
    renderAt('/notes/n1')
    await editor()

    const event = new KeyboardEvent('keydown', { key: 'p', metaKey: true, cancelable: true })
    act(() => window.dispatchEvent(event))
    expect(event.defaultPrevented).toBe(true)
    await waitFor(() => expect(print).toHaveBeenCalledOnce())
    expect(document.querySelector('.print-root')).toHaveTextContent('short note')
  })
})
