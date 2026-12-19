import { useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useEffect, useState } from 'react'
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
import { TopBar } from './TopBar'

/** The top bar over the page; on phones, a capture button within thumb's reach. */
export function AppLayout() {
  return (
    <TutorialProvider>
      <AppLayoutContent />
    </TutorialProvider>
  )
}

function AppLayoutContent() {
  const t = useT()
  const { pathname } = useLocation()
  const navigate = useNavigate()
  // Where it would only get in the way: capturing already, or writing.
  const capturing = pathname === '/capture' || pathname.startsWith('/notes/')
  const [shortcuts, setShortcuts] = useState(false)
  const [searching, setSearching] = useState(false)
  // Open on a page of its own, or on the first one (true).
  const [settings, setSettings] = useState<string | boolean>(false)
  const [about, setAbout] = useState(false)
  // The first visit opens on the welcome screen; the account menu brings it back.
  const { data: session } = useSession()
  const markWelcomeSeen = useMarkWelcomeSeen()
  const tutorial = useTutorial()
  const [welcome, setWelcome] = useState(() => session?.welcome_seen === false)
  const queryClient = useQueryClient()
  const closeWelcome = () => {
    if (!session?.welcome_seen) markWelcomeSeen.mutate()
    setWelcome(false)
  }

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
              onOpenAssistants={() => setSettings('assistants')}
              onCloseSettings={() => setSettings(false)}
            />
            <div className="flex h-full flex-col">
              <TopBar
                onSearch={() => setSearching(true)}
                onShortcuts={() => setShortcuts(true)}
                onWelcome={() => setWelcome(true)}
                onSettings={() => setSettings(true)}
                onAbout={() => setAbout(true)}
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
            {settings && (
              <SettingsDialog
                page={typeof settings === 'string' ? settings : undefined}
                onClose={() => {
                  setSettings(false)
                  // Closing it is the tutorial's "done here" too.
                  tutorial.complete('assistant')
                }}
              />
            )}
            {about && <AboutDialog onClose={() => setAbout(false)} />}
            {welcome && (
              <WelcomeDialog
                onClose={closeWelcome}
                onTour={() => {
                  closeWelcome()
                  tutorial.start()
                }}
                onExamples={() => {
                  closeWelcome()
                  navigate('/')
                }}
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
