import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { FileSearch } from './api'
import { FileSearchSetting } from './FileSearchSetting'

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderSetting(state: FileSearch, saveResult?: Response) {
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
    if (init?.method === 'PUT') {
      const { enabled } = JSON.parse(init.body as string) as { enabled: boolean }
      return saveResult ?? jsonResponse({ ...state, enabled })
    }
    return jsonResponse(state)
  })
  vi.stubGlobal('fetch', fetchMock)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <FileSearchSetting />
    </QueryClientProvider>,
  )
  return fetchMock
}

const on: FileSearch = { available: true, enabled: true, indexed: 120, total: 300 }

afterEach(() => vi.unstubAllGlobals())

describe('FileSearchSetting', () => {
  it('shows how far indexing has got while it is on', async () => {
    renderSetting(on)

    expect(await screen.findByRole('switch', { name: /Search inside files/ })).toBeChecked()
    expect(screen.getByText('120 of 300 files indexed')).toBeInTheDocument()
  })

  it('turns it off', async () => {
    const fetchMock = renderSetting(on)

    fireEvent.click(await screen.findByRole('switch', { name: /Search inside files/ }))

    await waitFor(() => expect(screen.getByRole('switch')).not.toBeChecked())
    expect(screen.getByText(/Files already indexed keep their text/)).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/server/file-search/',
      expect.objectContaining({ method: 'PUT', body: JSON.stringify({ enabled: false }) }),
    )
  })

  it("can't be turned on without the extractor", async () => {
    renderSetting({ available: false, enabled: true, indexed: 0, total: 4 })

    const toggle = await screen.findByRole('switch', { name: /Search inside files/ })
    expect(toggle).not.toBeChecked()
    expect(toggle).toBeDisabled()
    expect(screen.getByText(/doesn’t run the extractor/)).toBeInTheDocument()
  })

  it('says when there is nothing to index', async () => {
    renderSetting({ ...on, indexed: 0, total: 0 })

    expect(await screen.findByText('No files to index yet.')).toBeInTheDocument()
  })

  it("shows why it couldn't be changed", async () => {
    renderSetting(on, jsonResponse({ detail: 'Something went wrong.' }, 500))

    fireEvent.click(await screen.findByRole('switch', { name: /Search inside files/ }))

    expect(await screen.findByRole('alert')).toBeInTheDocument()
  })
})
