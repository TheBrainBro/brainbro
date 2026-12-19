import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AboutDialog } from './AboutDialog'

function renderWith(session: Record<string, unknown>) {
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async () =>
        new Response(JSON.stringify({ authenticated: true, user: null, ...session }), {
          headers: { 'Content-Type': 'application/json' },
        }),
    ),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <AboutDialog onClose={() => {}} />
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('AboutDialog', () => {
  it('links the source code the server says it runs', async () => {
    renderWith({ source_code_url: 'https://git.example.com/me/brainbro' })
    const link = await screen.findByRole('link', { name: 'Source code' })
    await vi.waitFor(() =>
      expect(link.getAttribute('href')).toBe('https://git.example.com/me/brainbro'),
    )
  })

  it('falls back to the BrainBro repository', async () => {
    renderWith({})
    const link = await screen.findByRole('link', { name: 'Source code' })
    expect(link.getAttribute('href')).toBe('https://github.com/TheBrainBro/brainbro')
  })

  it('tells admins about a newer version, with what changed in it', async () => {
    const url = 'https://github.com/TheBrainBro/brainbro/releases/tag/v1.4.0'
    renderWith({ version: '1.3.0', update_available: { version: '1.4.0', url } })
    // The version running shows right above it.
    expect(await screen.findByText('BrainBro 1.4.0 is available.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: "What's new" })).toHaveAttribute('href', url)
  })

  it('says nothing more without one', async () => {
    renderWith({ update_available: null })
    await screen.findByRole('link', { name: 'Source code' })
    expect(screen.queryByRole('link', { name: "What's new" })).not.toBeInTheDocument()
  })
})
