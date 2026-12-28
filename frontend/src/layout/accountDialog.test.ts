import type { Location } from 'react-router'
import { describe, expect, it } from 'vitest'

import { nextDialogState, type AccountDialog } from './accountDialog'

const at = (pathname: string, key = pathname): Location => ({
  pathname,
  search: '',
  hash: '',
  state: null,
  key,
})

describe('nextDialogState', () => {
  it('opens over the page it is opened from', () => {
    expect(nextDialogState(at('/boards'), null)).toEqual({ background: at('/boards'), depth: 1 })
  })

  it('over another dialog, keeps its page underneath, one step further back', () => {
    const open: AccountDialog = { name: 'about', state: { background: at('/boards'), depth: 1 } }

    expect(nextDialogState(at('/about'), open)).toEqual({ background: at('/boards'), depth: 2 })
  })

  it('over a dialog opened from a link, shows over the inbox like it', () => {
    const open: AccountDialog = { name: 'settings', page: 'profile', state: null }

    expect(nextDialogState(at('/settings/profile'), open)).toBeNull()
  })
})
