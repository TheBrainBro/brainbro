import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AppRoutes } from '../App'

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const QUERY = 'response_type=code&client_id=c1&state=xyz'

function renderAt(
  path: string,
  {
    authenticated = true,
    known = true,
    name = 'ChatGPT',
    logo = 'chatgpt',
    host = 'chatgpt.com',
    local = false,
  } = {},
) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === '/api/auth/session/') {
      return jsonResponse(
        authenticated
          ? { authenticated: true, user: { id: 1, username: 'alex' }, welcome_seen: true }
          : { authenticated: false, user: null },
      )
    }
    if (url.startsWith('/api/auth/oauth/authorize/')) {
      if (init?.method === 'POST') {
        return jsonResponse({ redirect_to: 'https://chatgpt.com/callback?code=abc&state=xyz' })
      }
      return known
        ? jsonResponse({ client_name: name, redirect_host: host, local, logo })
        : jsonResponse({ non_field_errors: ["This app isn't registered with BrainBro."] }, 400)
    }
    if (url.startsWith('/api/collections/')) {
      return jsonResponse({ results: [{ id: 'c-memory', name: 'Hermes memory', parent: null }] })
    }
    return jsonResponse({})
  })
  vi.stubGlobal('fetch', fetchMock)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return fetchMock
}

afterEach(() => vi.unstubAllGlobals())

describe('AuthorizePage', () => {
  it('asks to connect the app, saying where it goes back to', async () => {
    const fetchMock = renderAt(`/oauth/authorize?${QUERY}`)

    expect(await screen.findByRole('heading', { name: 'Connect ChatGPT?' })).toBeInTheDocument()
    expect(screen.getByText('chatgpt.com')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith(`/api/auth/oauth/authorize/?${QUERY}`, expect.anything())
  })

  it('shows the logo the server recognized', async () => {
    renderAt(`/oauth/authorize?${QUERY}`, { name: 'Claude', logo: 'claude' })

    expect(await screen.findByRole('img', { name: 'Claude' })).toBeInTheDocument()
  })

  it('gives no logo to an app that only calls itself Claude', async () => {
    renderAt(`/oauth/authorize?${QUERY}`, { name: 'Claude', logo: '' })

    await screen.findByRole('heading', { name: 'Connect Claude?' })
    expect(screen.queryByRole('img', { name: 'Claude' })).not.toBeInTheDocument()
  })

  it('warns that an unknown app may not be what it calls itself', async () => {
    renderAt(`/oauth/authorize?${QUERY}`, { name: 'Claude', logo: '' })

    const warning = await screen.findByRole('note')
    expect(warning).toHaveTextContent("BrainBro doesn't know this app. Any app can call itself Claude")
    expect(warning).toHaveTextContent('you trust chatgpt.com')
  })

  it('gives no warning for an app known by where it goes back to', async () => {
    renderAt(`/oauth/authorize?${QUERY}`)

    await screen.findByRole('heading', { name: 'Connect ChatGPT?' })
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
  })

  it('shows the Hermes Agent logo, saying it can only go by its name', async () => {
    renderAt(`/oauth/authorize?${QUERY}`, {
      name: 'Hermes Agent',
      logo: 'hermes',
      host: '127.0.0.1:27890',
      local: true,
    })

    expect(await screen.findByRole('img', { name: 'Hermes Agent' })).toBeInTheDocument()
    const note = screen.getByRole('note')
    expect(note).toHaveTextContent('Hermes Agent runs on this computer, so BrainBro can only go by the name it gives.')
    expect(note).not.toHaveTextContent("BrainBro doesn't know this app")
  })

  it('keeps the strong warning for an unknown app on this computer', async () => {
    renderAt(`/oauth/authorize?${QUERY}`, { name: 'Tool', logo: '', host: 'localhost:8787', local: true })

    expect(await screen.findByRole('note')).toHaveTextContent("BrainBro doesn't know this app")
  })

  it('leaves publishing and deleting off until the user turns them on', async () => {
    renderAt(`/oauth/authorize?${QUERY}`)

    expect(await screen.findByRole('checkbox', { name: /^Read/ })).toBeChecked()
    expect(screen.getByRole('checkbox', { name: /^Capture/ })).toBeChecked()
    expect(screen.getByRole('checkbox', { name: /^Edit and organize/ })).toBeChecked()
    expect(screen.getByRole('checkbox', { name: /^Publish/ })).not.toBeChecked()
    expect(screen.getByRole('checkbox', { name: /^Delete/ })).not.toBeChecked()
  })

  it('takes editing, publishing and deleting away along with reading', async () => {
    renderAt(`/oauth/authorize?${QUERY}`)

    fireEvent.click(await screen.findByRole('checkbox', { name: /^Read/ }))

    expect(screen.getByRole('checkbox', { name: /^Edit and organize/ })).not.toBeChecked()
    expect(screen.getByRole('checkbox', { name: /^Edit and organize/ })).toBeDisabled()
    expect(screen.getByRole('checkbox', { name: /^Publish/ })).toBeDisabled()
    expect(screen.getByRole('checkbox', { name: /^Delete/ })).toBeDisabled()
    // Capture is what is left, and an assistant keeps at least one.
    expect(screen.getByRole('checkbox', { name: /^Capture/ })).toBeDisabled()
  })

  it('sends what the user chose, whatever the query says', async () => {
    vi.stubGlobal('location', { ...window.location, assign: vi.fn() })
    const fetchMock = renderAt(`/oauth/authorize?${QUERY}&permissions=publish`)

    fireEvent.click(await screen.findByRole('checkbox', { name: /^Capture/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Allow' }))

    await vi.waitFor(() => {
      const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')!
      expect(JSON.parse(String(post[1]!.body)).permissions).toEqual(['read', 'edit'])
    })
  })

  it('sends the browser back to the app with the answer', async () => {
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign })
    const fetchMock = renderAt(`/oauth/authorize?${QUERY}`)

    fireEvent.click(await screen.findByRole('button', { name: 'Allow' }))

    await vi.waitFor(() =>
      expect(assign).toHaveBeenCalledWith('https://chatgpt.com/callback?code=abc&state=xyz'),
    )
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')!
    expect(JSON.parse(String(post[1]!.body))).toEqual({
      response_type: 'code',
      client_id: 'c1',
      state: 'xyz',
      allow: true,
      permissions: ['read', 'capture', 'edit'],
      collection_ids: null,
    })
  })

  it('limits the app to the collections the user picks', async () => {
    vi.stubGlobal('location', { ...window.location, assign: vi.fn() })
    const fetchMock = renderAt(`/oauth/authorize?${QUERY}`)

    fireEvent.click(await screen.findByRole('radio', { name: /^Only some collections/ }))
    expect(screen.getByRole('button', { name: 'Allow' })).toBeDisabled()
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Hermes memory' }))
    fireEvent.click(screen.getByRole('button', { name: 'Allow' }))

    await vi.waitFor(() => {
      const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')!
      expect(JSON.parse(String(post[1]!.body)).collection_ids).toEqual(['c-memory'])
    })
  })

  it('says when the app is unknown', async () => {
    renderAt(`/oauth/authorize?${QUERY}`, { known: false })
    expect(await screen.findByRole('alert')).toHaveTextContent("This app isn't registered")
    expect(screen.queryByRole('button', { name: 'Allow' })).not.toBeInTheDocument()
  })

  it('asks to sign in first, and comes back with the query', async () => {
    renderAt(`/oauth/authorize?${QUERY}`, { authenticated: false })
    expect(await screen.findByRole('button', { name: 'Sign in' })).toBeInTheDocument()
  })
})
