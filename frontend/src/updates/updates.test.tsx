import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { Session } from '../auth/session'
import { TopBar } from '../layout/TopBar'
import { UpdateAvailable } from './UpdateAvailable'
import { WhatsNew } from './WhatsNew'

const RELEASE = 'https://github.com/TheBrainBro/brainbro/releases/tag/v1.4.0'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function renderWith(session: Partial<Session>, children: ReactNode) {
  const fetch = vi.fn(async (url: string, _init?: RequestInit) =>
    url.includes('/auth/version-seen/') || url.includes('/auth/star/')
      ? new Response(null, { status: 204 })
      : new Response(
          JSON.stringify({ authenticated: true, user: { id: 1, username: 'alex' }, version: '1.4.0', ...session }),
          { headers: { 'Content-Type': 'application/json' } },
        ),
  )
  vi.stubGlobal('fetch', fetch)
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>,
  )
  return fetch
}

const seen = (fetch: ReturnType<typeof vi.fn>) =>
  waitFor(() =>
    expect(fetch).toHaveBeenCalledWith('/api/auth/version-seen/', expect.objectContaining({ method: 'POST' })),
  )

describe('WhatsNew', () => {
  it('tells about the update once, and closing it is seen', async () => {
    const fetch = renderWith({ updated_to: { version: '1.4.0', url: RELEASE } }, <WhatsNew />)

    expect(await screen.findByText('BrainBro was updated to 1.4.0')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: "See what's new" })).toHaveAttribute('href', RELEASE)

    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(screen.queryByRole('region', { name: "What's new" })).not.toBeInTheDocument())
    await seen(fetch)
  })

  it('counts opening the notes as seen', async () => {
    const fetch = renderWith({ updated_to: { version: '1.4.0', url: RELEASE } }, <WhatsNew />)
    fireEvent.click(await screen.findByRole('link', { name: "See what's new" }))
    await seen(fetch)
  })

  it('stays away without an update to tell', async () => {
    renderWith({ updated_to: null }, <WhatsNew />)
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(screen.queryByRole('region', { name: "What's new" })).not.toBeInTheDocument()
  })
})

const withMouse = (matches = true) =>
  vi.spyOn(window, 'matchMedia').mockImplementation(
    (query: string) =>
      ({ matches, media: query, addEventListener: () => {}, removeEventListener: () => {} }) as unknown as MediaQueryList,
  )

const starAnswer = (fetch: ReturnType<typeof vi.fn>, answer: string) =>
  waitFor(() =>
    expect(fetch).toHaveBeenCalledWith(
      '/api/auth/star/',
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ answer }) }),
    ),
  )

describe('asking for a star, after the news', () => {
  const update = { updated_to: { version: '1.4.0', url: RELEASE }, ask_for_star: true }
  const star = { name: 'Am I being useful?' }

  it('asks once the news is closed, and keeps a star', async () => {
    withMouse()
    const fetch = renderWith(update, <WhatsNew />)
    expect(screen.queryByRole('region', star)).not.toBeInTheDocument()

    fireEvent.click(await screen.findByRole('button', { name: 'Close' }))
    const link = await screen.findByRole('link', { name: 'Star on GitHub' })
    expect(link).toHaveAttribute('href', 'https://github.com/TheBrainBro/brainbro')

    fireEvent.click(link)
    await starAnswer(fetch, 'starred')
    expect(screen.queryByRole('region', star)).not.toBeInTheDocument()
  })

  it('keeps a "maybe later"', async () => {
    withMouse()
    const fetch = renderWith(update, <WhatsNew />)
    fireEvent.click(await screen.findByRole('button', { name: 'Close' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Maybe later' }))
    await starAnswer(fetch, 'later')
    expect(screen.queryByRole('region', star)).not.toBeInTheDocument()
  })

  it('asks nothing when the server says not to', async () => {
    withMouse()
    renderWith({ ...update, ask_for_star: false }, <WhatsNew />)
    fireEvent.click(await screen.findByRole('button', { name: 'Close' }))
    await waitFor(() => expect(screen.queryByRole('region', { name: "What's new" })).not.toBeInTheDocument())
    expect(screen.queryByRole('region', star)).not.toBeInTheDocument()
  })

  it('asks nothing on a phone', async () => {
    withMouse(false)
    renderWith(update, <WhatsNew />)
    fireEvent.click(await screen.findByRole('button', { name: 'Close' }))
    await waitFor(() => expect(screen.queryByRole('region', { name: "What's new" })).not.toBeInTheDocument())
    expect(screen.queryByRole('region', star)).not.toBeInTheDocument()
  })
})

describe('a newer release, for admins', () => {
  const update = { version: '1.5.0', url: RELEASE.replace('1.4.0', '1.5.0') }

  it('shows in Settings, Server, General, with the version running', async () => {
    renderWith({ update_available: update }, <UpdateAvailable withCurrent />)
    expect(
      await screen.findByText('BrainBro 1.5.0 is available. This server runs 1.4.0.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: "What's new" })).toHaveAttribute('href', update.url)
    // Installing it is up to the admin, outside BrainBro: the steps.
    expect(screen.getByRole('link', { name: 'How to update' })).toHaveAttribute(
      'href',
      'https://github.com/TheBrainBro/brainbro/blob/main/docs/deployment.md#upgrading',
    )
    expect(screen.queryByRole('link', { name: 'Update' })).not.toBeInTheDocument()
  })

  it('on Umbrel, opens the update in the app store of the same device', async () => {
    renderWith({ update_available: { ...update, source: 'umbrel' } }, <UpdateAvailable />)
    expect(await screen.findByRole('link', { name: 'Update' })).toHaveAttribute(
      'href',
      `http://${window.location.hostname}/community-app-store/brainbro/brainbro-app`,
    )
    expect(screen.getByRole('link', { name: "What's new" })).toHaveAttribute('href', update.url)
  })

  it('on Umbrel, from the public address, opens the app store on umbrel.local', async () => {
    renderWith(
      {
        update_available: { ...update, source: 'umbrel' },
        public_url: `https://${window.location.hostname}`,
      },
      <UpdateAvailable />,
    )
    expect(await screen.findByRole('link', { name: 'Update' })).toHaveAttribute(
      'href',
      'http://umbrel.local/community-app-store/brainbro/brainbro-app',
    )
  })

  it('marks the account menu and its About', async () => {
    const noop = () => {}
    renderWith(
      { update_available: update },
      <TopBar onSearch={noop} onShortcuts={noop} />,
    )

    fireEvent.click(await screen.findByRole('button', { name: 'Account (new version available)' }))
    expect(screen.getByTestId('update-dot')).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /^About.*New version available$/ })).toBeInTheDocument()
  })

  it('leaves the menu as it was without one', async () => {
    const noop = () => {}
    renderWith(
      { update_available: null },
      <TopBar onSearch={noop} onShortcuts={noop} />,
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Account' }))
    expect(screen.queryByTestId('update-dot')).not.toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'About' })).toBeInTheDocument()
  })
})
