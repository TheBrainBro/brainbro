import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { FeedbackProvider } from '../ui/FeedbackProvider'
import type { Blog } from './api'
import { BlogsPanel } from './BlogsPanel'

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const blog: Blog = {
  id: 's1',
  hostname: 'blog.example.com',
  collection: 'c1',
  title: '',
  description: '',
  author: '',
  author_url: '',
  show_author: true,
  avatar_url: null,
  social_image_url: null,
  icon_url: null,
  links: [],
  powered_by: true,
  status: 'unverified',
  checked_at: null,
  verified_at: null,
  pending_hostname: '',
  pending_status: 'unverified',
  url: 'https://blog.example.com/',
  records: [
    { type: 'CNAME', name: 'blog.example.com', value: 'brainbro.example.com' },
    {
      type: 'TXT',
      name: '_brainbro.blog.example.com',
      value: 'brainbro-site-verification=abc',
    },
  ],
  created_at: '2026-11-01T10:00:00Z',
}

const collections = [{ id: 'c1', name: 'Writing' }]

function renderPanel(blogs: Blog[], answers: Record<string, () => Response> = {}) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? 'GET'} ${url}`
    if (answers[key]) return answers[key]()
    if (key === 'GET /api/sites/') return jsonResponse(blogs)
    if (url.startsWith('/api/collections/')) {
      return jsonResponse({ count: 1, next: null, previous: null, results: collections })
    }
    return jsonResponse({ detail: 'Not found.' }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <FeedbackProvider>
        <BlogsPanel />
      </FeedbackProvider>
    </QueryClientProvider>,
  )
  return fetchMock
}

afterEach(() => vi.unstubAllGlobals())

describe('BlogsPanel', () => {
  it('adds a blog on a domain, with its collection', async () => {
    const fetchMock = renderPanel([], { 'POST /api/sites/': () => jsonResponse(blog, 201) })

    fireEvent.change(await screen.findByLabelText('Domain'), {
      target: { value: 'blog.example.com' },
    })
    await screen.findByRole('option', { name: 'Writing' })
    fireEvent.change(screen.getByLabelText('Collection'), { target: { value: 'c1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add blog' }))

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/sites/',
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({ hostname: 'blog.example.com', collection: 'c1' }),
        }),
      ),
    )
  })

  it('keeps the new blog form folded once there is a blog', async () => {
    renderPanel([blog])

    fireEvent.click(await screen.findByRole('button', { name: 'New blog' }))

    expect(screen.getByRole('form', { name: 'New blog' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('form', { name: 'New blog' })).not.toBeInTheDocument()
  })

  it('says why a domain is refused', async () => {
    renderPanel([], {
      'POST /api/sites/': () =>
        jsonResponse({ hostname: ['Another blog already uses this domain.'] }, 400),
    })

    fireEvent.change(await screen.findByLabelText('Domain'), {
      target: { value: 'blog.example.com' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Add blog' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Another blog already uses this domain.',
    )
  })

  it('shows the DNS records of an unverified blog and verifies it', async () => {
    const fetchMock = renderPanel([blog], {
      'POST /api/sites/s1/verify/': () => jsonResponse({ ...blog, status: 'checking' }, 202),
    })

    const card = await screen.findByRole('region', { name: 'blog.example.com' })
    expect(within(card).getByText('Not verified')).toBeInTheDocument()
    expect(within(card).getByLabelText('TXT record value')).toHaveValue(
      'brainbro-site-verification=abc',
    )
    expect(within(card).getByLabelText('CNAME record value')).toHaveValue('brainbro.example.com')
    fireEvent.click(within(card).getByRole('button', { name: 'Verify' }))

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/sites/s1/verify/',
        expect.objectContaining({ method: 'POST' }),
      ),
    )
  })

  it('links a verified blog and hides its records', async () => {
    renderPanel([{ ...blog, status: 'verified', verified_at: '2026-11-02T10:00:00Z' }])

    const card = await screen.findByRole('region', { name: 'blog.example.com' })
    expect(within(card).getByText('Verified')).toBeInTheDocument()
    expect(within(card).getByRole('link', { name: 'Open blog' })).toHaveAttribute(
      'href',
      'https://blog.example.com/',
    )
    expect(within(card).queryByLabelText('TXT record value')).not.toBeInTheDocument()
  })

  const verified: Blog = { ...blog, status: 'verified', verified_at: '2026-11-02T10:00:00Z' }

  it('folds the settings of a verified blog until asked for', async () => {
    renderPanel([verified])

    const card = await screen.findByRole('region', { name: 'blog.example.com' })
    const toggle = within(card).getByRole('button', { name: 'Blog settings' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(within(card).queryByLabelText('Blog name')).not.toBeInTheDocument()

    fireEvent.click(toggle)

    expect(within(card).getByLabelText('Blog name')).toBeInTheDocument()
  })
  const moving: Blog = {
    ...verified,
    pending_hostname: 'new.example.com',
    records: [
      { type: 'CNAME', name: 'new.example.com', value: 'brainbro.example.com' },
      {
        type: 'TXT',
        name: '_brainbro.new.example.com',
        value: 'brainbro-site-verification=abc',
      },
    ],
  }

  it('changes the domain of a verified blog', async () => {
    const fetchMock = renderPanel([verified], {
      'PATCH /api/sites/s1/': () => jsonResponse(moving),
    })

    const card = await screen.findByRole('region', { name: 'blog.example.com' })
    fireEvent.click(within(card).getByRole('button', { name: 'Change domain' }))
    expect(within(card).getByText(/keeps working at its current domain/)).toBeInTheDocument()
    fireEvent.change(within(card).getByLabelText('New domain'), {
      target: { value: ' new.example.com ' },
    })
    fireEvent.click(within(card).getAllByRole('button', { name: 'Save' })[0])

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/sites/s1/',
        expect.objectContaining({
          method: 'PATCH',
          body: JSON.stringify({ hostname: 'new.example.com' }),
        }),
      ),
    )
  })

  it('says why a new domain is refused', async () => {
    renderPanel([verified], {
      'PATCH /api/sites/s1/': () =>
        jsonResponse({ hostname: ['Another blog already uses this domain.'] }, 400),
    })

    const card = await screen.findByRole('region', { name: 'blog.example.com' })
    fireEvent.click(within(card).getByRole('button', { name: 'Change domain' }))
    fireEvent.change(within(card).getByLabelText('New domain'), {
      target: { value: 'new.example.com' },
    })
    fireEvent.click(within(card).getAllByRole('button', { name: 'Save' })[0])

    expect(await within(card).findByRole('alert')).toHaveTextContent(
      'Another blog already uses this domain.',
    )
    expect(within(card).getByLabelText('New domain')).toBeInTheDocument()
  })

  it('shows a pending domain with its records, and verifies it', async () => {
    const fetchMock = renderPanel([moving], {
      'POST /api/sites/s1/verify/': () =>
        jsonResponse({ ...moving, pending_status: 'checking' }, 202),
    })

    const card = await screen.findByRole('region', { name: 'blog.example.com' })
    expect(within(card).getByText('Moving to new.example.com')).toBeInTheDocument()
    expect(within(card).getByText('Verified')).toBeInTheDocument()
    expect(within(card).getByText('Not verified')).toBeInTheDocument()
    expect(within(card).getByLabelText('TXT record name')).toHaveValue('_brainbro.new.example.com')
    expect(within(card).queryByRole('button', { name: 'Change domain' })).not.toBeInTheDocument()
    fireEvent.click(within(card).getByRole('button', { name: 'Verify' }))

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/sites/s1/verify/',
        expect.objectContaining({ method: 'POST' }),
      ),
    )
  })

  it('can\'t verify a pending domain while it is being checked', async () => {
    renderPanel([{ ...moving, pending_status: 'checking' }])

    const card = await screen.findByRole('region', { name: 'blog.example.com' })
    expect(within(card).getByRole('button', { name: 'Verify' })).toBeDisabled()
  })

  it('calls a pending domain off', async () => {
    const fetchMock = renderPanel([moving], {
      'PATCH /api/sites/s1/': () => jsonResponse(verified),
    })

    const card = await screen.findByRole('region', { name: 'blog.example.com' })
    fireEvent.click(within(card).getByRole('button', { name: 'Keep current domain' }))

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/sites/s1/',
        expect.objectContaining({
          method: 'PATCH',
          body: JSON.stringify({ hostname: 'blog.example.com' }),
        }),
      ),
    )
  })

  it('reorders its links by dragging, or with the arrow keys', async () => {
    const fetchMock = renderPanel(
      [
        {
          ...blog,
          links: [
            { name: 'A', url: 'https://a.example' },
            { name: 'B', url: 'https://b.example' },
            { name: 'C', url: 'https://c.example' },
          ],
        },
      ],
      { 'PATCH /api/sites/s1/': () => jsonResponse(blog) },
    )

    const card = await screen.findByRole('region', { name: 'blog.example.com' })
    const handle = within(card).getByRole('button', { name: /^Move link 1/ })
    const rowOf = (input: HTMLElement) => input.parentElement as HTMLElement
    // Drag A onto C's row: A goes last.
    fireEvent.pointerDown(handle)
    fireEvent.dragStart(rowOf(handle), { dataTransfer: { effectAllowed: '' } })
    fireEvent.dragOver(rowOf(within(card).getByDisplayValue('C')))
    fireEvent.dragEnd(rowOf(within(card).getByDisplayValue('A')))
    expect(within(card).getByLabelText('Link 3 name')).toHaveValue('A')

    // C, now second, moves up with the keyboard.
    fireEvent.keyDown(within(card).getByRole('button', { name: /^Move link 2/ }), { key: 'ArrowUp' })
    fireEvent.click(within(card).getByRole('button', { name: 'Save' }))

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/sites/s1/',
        expect.objectContaining({
          method: 'PATCH',
          body: expect.stringContaining(
            JSON.stringify([
              { name: 'C', url: 'https://c.example' },
              { name: 'B', url: 'https://b.example' },
              { name: 'A', url: 'https://a.example' },
            ]),
          ),
        }),
      ),
    )
  })

  it('saves its links, leaving empty rows out', async () => {
    const fetchMock = renderPanel([blog], {
      'PATCH /api/sites/s1/': () => jsonResponse(blog),
    })

    const card = await screen.findByRole('region', { name: 'blog.example.com' })
    fireEvent.click(within(card).getByRole('button', { name: 'Add link' }))
    fireEvent.change(within(card).getByLabelText('Link 1 name'), { target: { value: 'Website' } })
    fireEvent.change(within(card).getByLabelText('Link 1 address'), {
      target: { value: 'https://alex.example.org' },
    })
    fireEvent.click(within(card).getByRole('button', { name: 'Add link' }))
    fireEvent.click(within(card).getByRole('button', { name: 'Save' }))

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/sites/s1/',
        expect.objectContaining({
          method: 'PATCH',
          body: JSON.stringify({
            title: '',
            description: '',
            author: '',
            author_url: '',
            links: [{ name: 'Website', url: 'https://alex.example.org' }],
          }),
        }),
      ),
    )
  })

  it('saves who signs the blog', async () => {
    const fetchMock = renderPanel([blog], {
      'PATCH /api/sites/s1/': () => jsonResponse({ ...blog, author: 'BrainBro' }),
    })
    const card = await screen.findByRole('region', { name: 'blog.example.com' })

    fireEvent.change(within(card).getByLabelText('Author'), { target: { value: ' BrainBro ' } })
    fireEvent.click(within(card).getByRole('button', { name: 'Save' }))

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/sites/s1/',
        expect.objectContaining({
          method: 'PATCH',
          body: JSON.stringify({
            title: '',
            description: '',
            author: 'BrainBro',
            author_url: '',
            links: [],
          }),
        }),
      ),
    )
  })

  it('saves the author’s website', async () => {
    const url = 'https://alex.example.com/'
    const fetchMock = renderPanel([blog], {
      'PATCH /api/sites/s1/': () => jsonResponse({ ...blog, author_url: url }),
    })
    const card = await screen.findByRole('region', { name: 'blog.example.com' })

    fireEvent.change(within(card).getByLabelText('Author’s website'), { target: { value: url } })
    fireEvent.click(within(card).getByRole('button', { name: 'Save' }))

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/sites/s1/',
        expect.objectContaining({
          method: 'PATCH',
          body: JSON.stringify({
            title: '',
            description: '',
            author: '',
            author_url: url,
            links: [],
          }),
        }),
      ),
    )
  })

  it('removes the blog’s social image', async () => {
    const fetchMock = renderPanel(
      [{ ...blog, social_image_url: '/api/sites/s1/social-image/?v=a' }],
      {
        'DELETE /api/sites/s1/social-image/': () =>
          jsonResponse({ ...blog, social_image_url: null }),
      },
    )
    const card = await screen.findByRole('region', { name: 'blog.example.com' })

    expect(card.querySelector('img')).toHaveAttribute('src', '/api/sites/s1/social-image/?v=a')
    fireEvent.click(within(card).getByRole('button', { name: 'Remove' }))

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/sites/s1/social-image/',
        expect.objectContaining({ method: 'DELETE' }),
      ),
    )
  })

  it('removes the blog’s icon', async () => {
    const fetchMock = renderPanel([{ ...blog, icon_url: '/api/sites/s1/icon/?v=a' }], {
      'DELETE /api/sites/s1/icon/': () => jsonResponse({ ...blog, icon_url: null }),
    })
    const card = await screen.findByRole('region', { name: 'blog.example.com' })

    expect(card.querySelector('img')).toHaveAttribute('src', '/api/sites/s1/icon/?v=a')
    fireEvent.click(within(card).getByRole('button', { name: 'Remove' }))

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/sites/s1/icon/',
        expect.objectContaining({ method: 'DELETE' }),
      ),
    )
  })

  it('hides the author line', async () => {
    const fetchMock = renderPanel([blog], {
      'PATCH /api/sites/s1/': () => jsonResponse({ ...blog, show_author: false }),
    })
    const card = await screen.findByRole('region', { name: 'blog.example.com' })

    fireEvent.click(within(card).getByRole('checkbox', { name: /Show the author/ }))

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/sites/s1/',
        expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ show_author: false }) }),
      ),
    )
  })

  it('removes the blog’s own photo', async () => {
    const fetchMock = renderPanel([{ ...blog, avatar_url: '/api/sites/s1/avatar/?v=a' }], {
      'DELETE /api/sites/s1/avatar/': () => jsonResponse({ ...blog, avatar_url: null }),
    })
    const card = await screen.findByRole('region', { name: 'blog.example.com' })

    expect(card.querySelector('img')).toHaveAttribute('src', '/api/sites/s1/avatar/?v=a')
    fireEvent.click(within(card).getByRole('button', { name: 'Remove' }))

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/sites/s1/avatar/',
        expect.objectContaining({ method: 'DELETE' }),
      ),
    )
  })

  it('turns "Powered by BrainBro" off', async () => {
    const fetchMock = renderPanel([blog], {
      'PATCH /api/sites/s1/': () => jsonResponse({ ...blog, powered_by: false }),
    })

    const card = await screen.findByRole('region', { name: 'blog.example.com' })
    fireEvent.click(within(card).getByRole('checkbox', { name: /Powered by BrainBro/ }))

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/sites/s1/',
        expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ powered_by: false }) }),
      ),
    )
  })

  it('deletes a blog after asking', async () => {
    const fetchMock = renderPanel([blog], {
      'DELETE /api/sites/s1/': () => new Response(null, { status: 204 }),
    })

    const card = await screen.findByRole('region', { name: 'blog.example.com' })
    fireEvent.click(within(card).getByRole('button', { name: 'Delete blog' }))
    const dialog = await screen.findByRole('alertdialog', { name: 'Delete the blog at blog.example.com?' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete blog' }))

    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/sites/s1/',
        expect.objectContaining({ method: 'DELETE' }),
      ),
    )
  })
})
