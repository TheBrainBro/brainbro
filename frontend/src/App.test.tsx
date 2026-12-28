import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, useLocation, useNavigate } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AppRoutes } from './App'

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

// Outside AppRoutes so this sees the URL in the address bar, not the page under a dialog.
function HistoryControls() {
  const { pathname, search, hash } = useLocation()
  const navigate = useNavigate()
  return (
    <>
      <output data-testid="url">{pathname + search + hash}</output>
      <button onClick={() => navigate(-1)}>Browser back</button>
      <button onClick={() => navigate(1)}>Browser forward</button>
    </>
  )
}

function renderAt(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <HistoryControls />
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const user = { id: 1, username: 'alex', email: '', is_staff: true }

// Signed in, with no notes to link to.
const signedIn = async (url: string) =>
  jsonResponse(
    url.includes('/auth/session/')
      ? { authenticated: true, user }
      : url.includes('/items/note-titles/')
        ? []
        : { count: 0, results: [], next: null },
  )

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('auth routing', () => {
  it('redirects anonymous users to the login page', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse({ authenticated: false, user: null })))
    renderAt('/boards')
    expect(await screen.findByText('Sign in to your second brain')).toBeInTheDocument()
  })

  it('shows the app to authenticated users', async () => {
    vi.stubGlobal('fetch', vi.fn(signedIn))
    renderAt('/boards')
    expect(await screen.findByRole('heading', { name: 'Boards' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Account' }))
    expect(screen.getByRole('menu')).toHaveTextContent('alex')
  })

  it('says it is offline, not broken, when the session cannot be fetched without network', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('Failed to fetch'))))
    const onLine = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
    renderAt('/')
    expect(await screen.findByRole('heading', { name: "You're offline" })).toBeInTheDocument()
    expect(screen.getByText(/Anything you share is kept on this device/)).toBeInTheDocument()
    onLine.mockRestore()
  })

  it('opens the keyboard shortcuts with ? or from the account menu, not while typing', async () => {
    vi.stubGlobal('fetch', vi.fn(signedIn))
    renderAt('/')
    const input = await screen.findByRole('textbox', { name: 'Capture' })

    fireEvent.keyDown(input, { key: '?' })
    expect(screen.queryByRole('dialog', { name: 'Keyboard shortcuts' })).toBeNull()

    fireEvent.keyDown(window, { key: '?' })
    const dialog = screen.getByRole('dialog', { name: 'Keyboard shortcuts' })
    fireEvent.keyDown(dialog, { key: 'Escape' })
    expect(dialog).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Account' }))
    fireEvent.click(screen.getByRole('menuitem', { name: /Keyboard shortcuts/ }))
    expect(screen.getByRole('dialog', { name: 'Keyboard shortcuts' })).toBeInTheDocument()
  })

  it('goes back to the login page after signing out', async () => {
    let signedIn = true
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url.includes('/items/note-titles/')) return jsonResponse([])
        if (url.endsWith('/auth/logout/')) {
          signedIn = false
          return new Response(null, { status: 204 })
        }
        return jsonResponse(signedIn ? { authenticated: true, user } : { authenticated: false, user: null })
      }),
    )
    renderAt('/boards')
    fireEvent.click(await screen.findByRole('button', { name: 'Account' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Sign out' }))
    expect(await screen.findByText('Sign in to your second brain')).toBeInTheDocument()
  })

  it('logs in and sends the CSRF token', async () => {
    document.cookie = 'csrftoken=abc123'
    const fetchMock = vi.fn(async (url: string) => {
      if (url.endsWith('/auth/login/')) return jsonResponse({ authenticated: true, user })
      if (url.includes('/items/note-titles/')) return jsonResponse([])
      if (url.includes('/items/')) return jsonResponse({ count: 0, next: null, previous: null, results: [] })
      return jsonResponse({ authenticated: false, user: null })
    })
    vi.stubGlobal('fetch', fetchMock)
    renderAt('/')

    fireEvent.change(await screen.findByLabelText('Username'), { target: { value: 'alex' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByRole('heading', { name: 'Inbox' })).toBeInTheDocument()
    const [, init] = fetchMock.mock.calls.find(([url]) => url.endsWith('/auth/login/'))! as unknown as [
      string,
      RequestInit,
    ]
    expect(new Headers(init.headers).get('X-CSRFToken')).toBe('abc123')
  })
})

describe('account dialog routes', () => {
  async function at(url: string) {
    await waitFor(() => expect(screen.getByTestId('url').textContent).toBe(url))
  }

  it('keeps the page mounted, follows tab history and closes to the original URL', async () => {
    vi.stubGlobal('fetch', vi.fn(signedIn))
    renderAt('/boards?view=all#recent')
    const boards = await screen.findByRole('heading', { name: 'Boards' })
    fireEvent.click(screen.getByRole('button', { name: 'Account' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Settings' }))
    await at('/settings/profile')
    const dialog = screen.getByRole('dialog', { name: 'Settings' })
    const appearance = within(dialog).getByRole('link', { name: 'Appearance' })
    expect(appearance).toHaveAttribute('href', '/settings/appearance')
    fireEvent.click(appearance)
    await at('/settings/appearance')
    expect(appearance).toHaveAttribute('aria-current', 'page')
    fireEvent.click(screen.getByText('Browser back'))
    await at('/settings/profile')
    expect(within(dialog).getByRole('heading', { name: 'Profile' })).toBeInTheDocument()
    fireEvent.click(screen.getByText('Browser forward'))
    await at('/settings/appearance')
    fireEvent.keyDown(dialog, { key: 'Escape' })
    await at('/boards?view=all#recent')
    expect(dialog).not.toBeInTheDocument()
    expect(boards).toBeInTheDocument()
  })

  it.each([
    ['About', '/about'],
    ['Getting started', '/getting-started'],
  ])('opens %s from the menu, from history and as a fresh link', async (label, url) => {
    vi.stubGlobal('fetch', vi.fn(signedIn))
    const view = renderAt('/boards')
    fireEvent.click(await screen.findByRole('button', { name: 'Account' }))
    const link = screen.getByRole('menuitem', { name: label })
    expect(link).toHaveAttribute('href', url)
    fireEvent.click(link)
    await at(url)
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Browser back'))
    await at('/boards')
    expect(screen.queryByRole('dialog')).toBeNull()
    fireEvent.click(screen.getByText('Browser forward'))
    await at(url)
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    view.unmount()

    renderAt(url)
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveAttribute('aria-labelledby', label === 'About' ? 'about-title' : 'welcome-title')
  })

  it('opens a shared tab over the inbox even on a first visit and closes inside the app', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: string) =>
      url.includes('/auth/session/')
        ? jsonResponse({ authenticated: true, user, welcome_seen: false })
        : signedIn(url),
    ))
    renderAt('/settings/language')
    const dialog = await screen.findByRole('dialog', { name: 'Settings' })
    expect(within(dialog).getByRole('heading', { name: 'Language' })).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }))
    await at('/')
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it.each(['/settings', '/settings/unknown', '/settings/email', '/settings/sample-content'])(
    'replaces unavailable or missing pages with Profile for %s',
    async (url) => {
      vi.stubGlobal('fetch', vi.fn(async (path: string) =>
        path.includes('/auth/session/')
          ? jsonResponse({ authenticated: true, user: { ...user, is_staff: false } })
          : signedIn(path),
      ))
      renderAt(url)
      await at('/settings/profile')
      expect(screen.getByRole('heading', { name: 'Profile' })).toBeInTheDocument()
      expect(screen.queryByRole('link', { name: 'Email' })).toBeNull()
    },
  )

  it('returns to the requested settings tab after signing in', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: string) => {
      if (url.endsWith('/auth/session/')) return jsonResponse({ authenticated: false, user: null })
      if (url.endsWith('/auth/login/')) return jsonResponse({ authenticated: true, user })
      return signedIn(url)
    }))
    renderAt('/settings/appearance')
    fireEvent.change(await screen.findByLabelText('Username'), { target: { value: 'alex' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('heading', { name: 'Appearance' })).toBeInTheDocument()
    await at('/settings/appearance')
  })
})

describe('inbox section', () => {
  it('keeps the inbox marked in the top bar from archive and deleted, with a way back', async () => {
    vi.stubGlobal('fetch', vi.fn(signedIn))
    renderAt('/archive')

    expect(await screen.findByRole('heading', { name: 'Archive' })).toBeInTheDocument()
    const topBar = screen.getByRole('banner')
    expect(within(topBar).getByRole('link', { name: 'Inbox' })).toHaveClass('text-accent-600')
    expect(within(topBar).getByRole('link', { name: 'Boards' })).not.toHaveClass('text-accent-600')

    const main = screen.getByRole('main')
    expect(within(main).getByRole('link', { name: 'Archive' })).toHaveAttribute('aria-current', 'page')
    fireEvent.click(within(main).getByRole('link', { name: 'Inbox' }))
    expect(await screen.findByRole('heading', { name: 'Inbox' })).toBeInTheDocument()
    expect(within(main).queryByRole('link', { name: 'Inbox' })).not.toBeInTheDocument()
  })
})
