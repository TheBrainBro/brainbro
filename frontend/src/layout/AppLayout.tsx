import { useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, Outlet, useLocation, useNavigate } from 'react-router'

import { useMarkWelcomeSeen, useSession } from '../auth/session'
import { CaptureProvider } from '../capture/CaptureProvider'
import { useT } from '../i18n/i18n'
import { isEditable } from '../lib/dom'
import { followChanges } from '../live/changes'
import { NoteTitlesProvider } from '../notes/NoteTitlesProvider'
import { WelcomeDialog } from '../onboarding/WelcomeDialog'
import { TutorialGuide } from '../onboarding/TutorialGuide'
import { TutorialPill } from '../onboarding/TutorialPill'
import { TutorialProvider } from '../onboarding/TutorialContext'
import { useTutorial } from '../onboarding/tutorial'
import { SearchPalette } from '../search/SearchPalette'
import { SettingsDialog } from '../settings/SettingsDialog'
import { ShareReceiver } from '../share/ShareReceiver'
import { FeedbackProvider } from '../ui/FeedbackProvider'
import { ShortcutsDialog } from '../ui/ShortcutsDialog'
import { WhatsNew } from '../updates/WhatsNew'
import { ViewerProvider } from '../viewer/ViewerProvider'
import { AboutDialog } from './AboutDialog'
import { dialogState, nextDialogState, type AccountDialog } from './accountDialog'
import { TopBar } from './TopBar'

type LayoutProps = { dialog: AccountDialog }

/** The top bar over the page; on phones, a capture button within thumb's reach. */
export function AppLayout({ dialog }: LayoutProps) {
  return (
    <TutorialProvider>
      <AppLayoutContent dialog={dialog} />
    </TutorialProvider>
  )
}

function AppLayoutContent({ dialog }: LayoutProps) {
  const t = useT()
  const location = useLocation()
  const { pathname } = location
  const navigate = useNavigate()
  // Where it would only get in the way: capturing already, or writing.
  const capturing = pathname === '/capture' || pathname.startsWith('/notes/')
  const [shortcuts, setShortcuts] = useState(false)
  const [searching, setSearching] = useState(false)
  const { data: session } = useSession()
  const { mutate: markWelcomeSeen } = useMarkWelcomeSeen()
  const tutorial = useTutorial()
  const queryClient = useQueryClient()

  function closeDialog() {
    // The tutorial may ask to close Settings when no dialog is open: stay on the page.
    if (!dialog) return
    if (dialog.state) navigate(-dialog.state.depth)
    else navigate('/', { replace: true })
  }

  // The tour's panel stays usable over a dialog.
  function openAssistants() {
    navigate('/settings/assistants', { state: nextDialogState(location, dialog) })
  }

  // Only offer the tour on entry, and never over an explicit dialog link.
  const firstVisit = useRef(!dialog && session?.welcome_seen === false)
  useEffect(() => {
    if (!firstVisit.current) return
    firstVisit.current = false
    navigate('/getting-started', { state: dialogState(location) })
  }, [location, navigate])

  // Browser Back dismisses a dialog just like Escape or the close button.
  const previous = useRef(dialog?.name)
  useEffect(() => {
    if (previous.current === 'getting-started' && !dialog && session?.welcome_seen === false) {
      markWelcomeSeen()
    }
    if (previous.current === 'settings' && !dialog) tutorial.complete('assistant')
    previous.current = dialog?.name
  }, [dialog, session?.welcome_seen, markWelcomeSeen, tutorial])

  // What changes elsewhere (other devices, assistants) shows up here as it happens.
  useEffect(() => followChanges(queryClient), [queryClient])

  // `?` lists the shortcuts of the screen it's pressed on; Ctrl/Cmd+K
  // searches from anywhere, text fields included.
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'k' && (event.metaKey || event.ctrlKey) && !event.altKey) {
        event.preventDefault()
        setSearching(true)
        return
      }
      if (event.key !== '?' || event.metaKey || event.ctrlKey || isEditable(event.target)) return
      event.preventDefault()
      setShortcuts(true)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  return (
    <FeedbackProvider>
      <CaptureProvider>
        <NoteTitlesProvider>
          <ViewerProvider>
            <ShareReceiver />
            <TutorialPill />
            {/* Phones show it in the tour pill's corner: one at a time. */}
            {!tutorial.minimized && <WhatsNew />}
            <TutorialGuide
              onOpenAssistants={openAssistants}
              onCloseSettings={closeDialog}
            />
            {/* Editors that finish loading behind a dialog must not take focus from it. */}
            <div className="flex h-full flex-col" inert={dialog !== null}>
              <TopBar
                onSearch={() => setSearching(true)}
                onShortcuts={() => setShortcuts(true)}
              />
              {/* Inbox, Archive and Deleted keep the scrollbar's space, so switching tabs doesn't shift them. */}
              <main className="min-h-0 min-w-0 flex-1 overflow-auto has-[.keep-gutter]:[scrollbar-gutter:stable]">
                <Outlet />
              </main>
              {!capturing && (
                <Link
                  to="/capture"
                  aria-label={t('layout.capture')}
                  className="fixed right-4 bottom-[max(1rem,env(safe-area-inset-bottom))] z-30 flex size-14 items-center justify-center rounded-full bg-accent-600 text-white shadow-lg shadow-accent-600/30 transition hover:bg-accent-500 active:scale-95 md:hidden"
                >
                  <Plus className="size-6" aria-hidden="true" />
                </Link>
              )}
            </div>
            {searching && <SearchPalette onClose={() => setSearching(false)} />}
            {dialog?.name === 'settings' && (
              <SettingsDialog page={dialog.page} state={dialog.state} onClose={closeDialog} />
            )}
            {dialog?.name === 'about' && <AboutDialog onClose={closeDialog} />}
            {dialog?.name === 'getting-started' && (
              <WelcomeDialog
                onClose={closeDialog}
                onTour={() => {
                  closeDialog()
                  tutorial.start()
                }}
                onExamples={() => navigate('/', { replace: true })}
              />
            )}
            {shortcuts && (
              <ShortcutsDialog pathname={pathname} onClose={() => setShortcuts(false)} />
            )}
          </ViewerProvider>
        </NoteTitlesProvider>
      </CaptureProvider>
    </FeedbackProvider>
  )
}
