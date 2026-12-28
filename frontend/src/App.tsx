import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { lazy, Suspense } from 'react'
import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router'

import { RequireAuth } from './auth/RequireAuth'
import { useAccountDialog, usePageLocation } from './layout/accountDialog'
import { AppLayout } from './layout/AppLayout'
import { AuthorizePage } from './pages/AuthorizePage'
import { BoardsPage } from './pages/BoardsPage'
import { CapturePage } from './pages/CapturePage'
import { CollectionPage, CollectionsPage } from './pages/CollectionsPage'
import { ForgotPasswordPage } from './pages/ForgotPasswordPage'
import { InboxPage } from './pages/InboxPage'
import { JoinPage } from './pages/JoinPage'
import { LoginPage } from './pages/LoginPage'
import {
  LegacyPublicNotePage,
  PublicAuthorPage,
  PublicIndexPage,
  PublicNotePage,
} from './pages/PublicPage'
import { ResetPasswordPage } from './pages/ResetPasswordPage'
import { SharePage } from './pages/SharePage'
import { TrashPage } from './pages/TrashPage'

// The editor (CodeMirror) loads when a note is first opened, not with the inbox.
const NotePage = lazy(() =>
  import('./pages/NotePage').then((module) => ({ default: module.NotePage })),
)

// The force layout loads with the graph.
const GraphPage = lazy(() =>
  import('./pages/GraphPage').then((module) => ({ default: module.GraphPage })),
)

// The mind map brings React Flow too.
const MindMapPage = lazy(() =>
  import('./pages/MindMapPage').then((module) => ({ default: module.MindMapPage })),
)

// React Flow loads with the first board opened.
const BoardPage = lazy(() =>
  import('./pages/BoardPage').then((module) => ({ default: module.BoardPage })),
)

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
})

export function AppRoutes() {
  const location = useLocation()
  const dialog = useAccountDialog()
  // Keep the current page mounted under account dialogs. A pasted link has
  // no background in history, so it opens over the inbox.
  const { background, replacePage } = usePageLocation(location, dialog)
  return (
    <Routes location={background}>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/join/:token" element={<JoinPage />} />
      <Route path="/forgot-password" element={<ForgotPasswordPage />} />
      <Route path="/reset-password/:uid/:token" element={<ResetPasswordPage />} />
      {/* Published notes: open to anyone, signed in or not. */}
      <Route path="/p" element={<PublicIndexPage />} />
      <Route path="/p/:slug" element={<LegacyPublicNotePage />} />
      {/* `/@<handle>` and `/@<handle>/<slug>`: the pages check the `@`. */}
      <Route path="/:handle" element={<PublicAuthorPage />} />
      <Route path="/:handle/:slug" element={<PublicNotePage />} />
      <Route element={<RequireAuth from={location.pathname + location.search} />}>
        <Route path="/oauth/authorize" element={<AuthorizePage />} />
        <Route element={<AppLayout dialog={dialog} />}>
          <Route index element={<InboxPage />} />
          <Route path="archive" element={<InboxPage archived />} />
          <Route path="deleted" element={<TrashPage />} />
          <Route path="capture" element={<CapturePage />} />
          <Route path="share" element={<SharePage />} />
          <Route path="boards" element={<BoardsPage />} />
          <Route
            path="boards/:id"
            element={
              <Suspense>
                <BoardPage />
              </Suspense>
            }
          />
          <Route path="collections" element={<CollectionsPage />} />
          <Route
            path="graph"
            element={
              <Suspense>
                <GraphPage />
              </Suspense>
            }
          />
          <Route path="collections/:id" element={<CollectionPage />} />
          <Route
            path="collections/:id/mindmap"
            element={
              <Suspense>
                <MindMapPage />
              </Suspense>
            }
          />
          <Route
            path="notes/:id"
            element={
              <Suspense>
                <NotePage replacePage={replacePage} />
              </Suspense>
            }
          />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Route>
    </Routes>
  )
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </QueryClientProvider>
  )
}
