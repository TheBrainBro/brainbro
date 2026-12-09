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
    const bar = screen.getByRole('progressbar', { name: 'Preparing your files' })
    expect(bar).toHaveAttribute('aria-valuenow', '120')
    expect(bar).toHaveAttribute('aria-valuetext', '120 of 300 files')
    expect(screen.getByText('Your server may be slower until it finishes.')).toBeInTheDocument()
  })

  it('turns it off', async () => {
    const fetchMock = renderSetting(on)

    fireEvent.click(await screen.findByRole('switch', { name: /Search inside files/ }))

    await waitFor(() => expect(screen.getByRole('switch')).not.toBeChecked())
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/server/file-search/',
      expect.objectContaining({ method: 'PUT', body: JSON.stringify({ enabled: false }) }),
    )
  })

  it('says when every file is ready', async () => {
    renderSetting({ ...on, indexed: 300 })

    expect(await screen.findByText('All your files can be searched.')).toBeInTheDocument()
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
  })

  it("can't be turned on where the server can't read files", async () => {
    renderSetting({ available: false, enabled: true, indexed: 0, total: 4 })

    const toggle = await screen.findByRole('switch', { name: /Search inside files/ })
    expect(toggle).not.toBeChecked()
    expect(toggle).toBeDisabled()
    expect(screen.getByText('Not available on this server.')).toBeInTheDocument()
  })

  it('shows no bar when there are no files', async () => {
    renderSetting({ ...on, indexed: 0, total: 0 })

    expect(await screen.findByRole('switch')).toBeChecked()
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
  })

  it("shows why it couldn't be changed", async () => {
    renderSetting(on, jsonResponse({ detail: 'Something went wrong.' }, 500))

    fireEvent.click(await screen.findByRole('switch', { name: /Search inside files/ }))

    expect(await screen.findByRole('alert')).toBeInTheDocument()
  })
})
