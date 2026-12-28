import { useLocation, useMatch, type Location } from 'react-router'

// Each tab is a history entry. Keep the original location (including its key,
// search and hash) and how many entries Close should go back to reach it.
export type DialogState = { background: Location; depth: number }

export function dialogState(background: Location): DialogState {
  return { background, depth: 1 }
}

export type AccountDialog = {
  name: 'settings' | 'about' | 'getting-started'
  page?: string
  state: DialogState | null
} | null

export function useAccountDialog(): AccountDialog {
  const location = useLocation()
  const settings = useMatch('/settings/:page?')
  const about = useMatch('/about')
  const welcome = useMatch('/getting-started')
  if (!settings && !about && !welcome) return null

  return {
    name: settings ? 'settings' : about ? 'about' : 'getting-started',
    page: settings?.params.page,
    state: location.state as DialogState | null,
  }
}
