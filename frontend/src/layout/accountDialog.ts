import { useEffect, useState } from 'react'
import { useLocation, useMatch, useNavigate, type Location } from 'react-router'

// Each tab is a history entry. Keep the original location (including its key,
// search and hash) and how many entries Close should go back to reach it.
export type DialogState = { background: Location; depth: number }

export function dialogState(background: Location): DialogState {
  return { background, depth: 1 }
}

/**
 * The state of a dialog opened from `location`. Over another dialog it keeps
 * that one's page underneath, one more step back, never the dialog's own
 * address (`/about` would read as a public page). A dialog opened from a link
 * has none, and shows over the inbox like it.
 */
export function nextDialogState(location: Location, open: AccountDialog): DialogState | null {
  if (!open) return dialogState(location)
  return open.state && { ...open.state, depth: open.state.depth + 1 }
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

/** Replace the page underneath a dialog without dismissing it or losing its edits. */
export function usePageLocation(location: Location, dialog: AccountDialog) {
  const navigate = useNavigate()
  const page = dialog ? dialog.state?.background : location

  // Only the current history entry can be replaced. Remember the new path by
  // the original page key so Back, Forward and Close repair older entries too.
  // On reload the dialog's stored background already has the updated path.
  const [replacement, setReplacement] = useState(dialog?.state?.background)
  const pending = replacement && page?.key === replacement.key && page.pathname !== replacement.pathname
    ? replacement
    : null

  useEffect(() => {
    if (!pending) return
    if (dialog?.state) {
      navigate(location, { replace: true, state: { ...dialog.state, background: pending } })
    } else {
      navigate(pending, { replace: true, state: pending.state })
    }
  }, [pending, dialog, location, navigate])

  function replacePage(pathname: string) {
    if (page) setReplacement({ ...page, pathname, search: '', hash: '' })
  }

  // Render the saved page immediately, even while the address bar catches up.
  return { background: pending ?? page ?? '/', replacePage }
}
