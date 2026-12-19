import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { noteTitleIndex, NoteTitlesContext } from '../notes/wikilinks'
import { Markdown } from './Markdown'

describe('Markdown wikilinks', () => {
  it('open the note they point to, then call onFollow', () => {
    const titles = [{ id: 'n1', title: 'Plan' }]
    const open = vi.fn()
    const onFollow = vi.fn()
    const card = vi.fn()
    render(
      <NoteTitlesContext value={{ titles, index: noteTitleIndex(titles), open }}>
        <div onClick={card}>
          <Markdown onFollow={onFollow}>{'See [[plan|the plan]] and [[Nowhere]]'}</Markdown>
        </div>
      </NoteTitlesContext>,
    )

    fireEvent.click(screen.getByRole('link', { name: 'the plan' }))

    expect(open).toHaveBeenCalledWith('n1')
    expect(onFollow).toHaveBeenCalled()
    expect(card).not.toHaveBeenCalled()
    expect(screen.getByText('Nowhere')).toHaveClass('wikilink-unresolved')
  })
})

describe('Markdown files', () => {
  const images = {
    'attachments/clip.mp4': {
      status: 'ready' as const,
      url: null,
      kind: 'video' as const,
      file_url: '/api/note-images/1/original/?v=a.mp4',
    },
    'attachments/a.pdf': {
      status: 'ready' as const,
      url: null,
      kind: 'file' as const,
      file_url: '/api/note-images/2/original/?v=a.pdf',
      filename: 'a.pdf',
      size: 2048,
    },
  }

  it('play or download in place, without opening the card around them', () => {
    const card = vi.fn()
    const { container } = render(
      <div onClick={card}>
        <Markdown images={images}>
          {'![](attachments/clip.mp4)\n\n![Tickets](attachments/a.pdf)'}
        </Markdown>
      </div>,
    )

    const player = container.querySelector('video')!
    expect(player).toHaveAttribute('src', images['attachments/clip.mp4'].file_url)
    fireEvent.click(player)
    const file = screen.getByRole('link', { name: 'Tickets 2 KB' })
    expect(file).toHaveAttribute('href', images['attachments/a.pdf'].file_url)
    fireEvent.click(file)

    expect(card).not.toHaveBeenCalled()
  })
})
