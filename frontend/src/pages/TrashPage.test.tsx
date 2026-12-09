import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { TrashEntry } from '../trash/api'
import { FeedbackProvider } from '../ui/FeedbackProvider'
import { TrashPage } from './TrashPage'

const now = Date.now()
const day = 24 * 3600 * 1000

function entry(fields: Partial<TrashEntry>): TrashEntry {
  return {
    id: 'note',
    kind: 'note',
    title: 'Trip plan',
    deleted_at: new Date(now - 2 * day).toISOString(),
    expires_at: new Date(now + 28 * day).toISOString(),
    deleted_by: '',
    deleted_via: 'web',
    deleted_logo: '',
    item_count: 1,
    collection_count: 0,
    ...fields,
  }
}

let entries: TrashEntry[]
let fetchMock: ReturnType<typeof vi.fn>

beforeEach(() => {
  entries = [
    entry({}),
    entry({
      id: 'work',
      kind: 'collection',
      title: 'Work',
      deleted_by: 'Claude',
      deleted_via: 'mcp',
      item_count: 3,
      collection_count: 2,
    }),
  ]
  fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/restore/')) return Response.json({ items: [] })
    if (url.endsWith('/empty/')) return Response.json({ deleted: entries.length })
    if (init?.method === 'DELETE') return new Response(null, { status: 204 })
    return Response.json({ count: entries.length, results: entries })
  })
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

function renderPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <FeedbackProvider>
          <TrashPage />
        </FeedbackProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function call(url: string) {
  return fetchMock.mock.calls.find(([called]) => called === url)
}

describe('TrashPage', () => {
  it('lists what was deleted, by whom and what went with it', async () => {
    renderPage()
    const rows = await screen.findAllByRole('listitem')
    expect(rows[0]).toHaveTextContent('Trip plan')
    expect(rows[0]).toHaveTextContent('Note')
    expect(rows[0]).toHaveTextContent('deleted 2 days ago')
    expect(rows[1]).toHaveTextContent('Work')
    expect(rows[1]).toHaveTextContent('1 collection inside, 3 items')
    expect(rows[1]).toHaveTextContent('by Claude')
  })

  it('restores an entry', async () => {
    renderPage()
    const [row] = await screen.findAllByRole('listitem')
    fireEvent.click(within(row).getByRole('button', { name: 'Restore' }))
    await waitFor(() => expect(call('/api/trash/note/restore/')).toBeTruthy())
    expect(await screen.findByRole('status')).toHaveTextContent('Restored Trip plan')
  })

  it('deletes an entry forever, after asking', async () => {
    renderPage()
    const [row] = await screen.findAllByRole('listitem')
    fireEvent.click(within(row).getByRole('button', { name: 'Delete forever' }))
    const confirm = await screen.findByRole('alertdialog', { name: 'Delete “Trip plan” forever?' })
    fireEvent.click(within(confirm).getByRole('button', { name: 'Delete forever' }))
    await waitFor(() =>
      expect(call('/api/trash/note/')?.[1]).toMatchObject({ method: 'DELETE' }),
    )
  })

  it('empties the trash, after asking', async () => {
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Delete all forever' }))
    const confirm = await screen.findByRole('alertdialog', {
      name: 'Delete all 2 things forever?',
    })
    fireEvent.click(within(confirm).getByRole('button', { name: 'Delete all forever' }))
    await waitFor(() => expect(call('/api/trash/empty/')).toBeTruthy())
  })

  it('says when there is nothing in it', async () => {
    entries = []
    renderPage()
    expect(await screen.findByText('Nothing deleted')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete all forever' })).not.toBeInTheDocument()
  })
})
